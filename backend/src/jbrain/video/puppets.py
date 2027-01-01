"""Talking puppets for videos (docs/plans/PUPPETS_PLAN.md).

A puppet is an SVG rig plus how it talks: a mouth style and colors, a motion profile and a
seed. `jb_puppet.js` animates any rig that marks its head, eyes and mouth (§2), so the rig's
look is free and this module only has to keep it safe and keep two of them on one page apart.

`sanitize_rig` is the fence (§2 "Sanitizing"): a rig is drawn inline in the owner's browser and
in the renderer, so it is parsed and written out again from an allowlist, never passed through.
It runs on every embed, not only when a rig is made, so a tightened list covers older rigs.
The parser is the standard library's, after refusing any `<!` declaration and `<?` instruction:
without a DOCTYPE there are no entities to expand, which is what makes it safe to parse.

A painted puppet (picture mode, `puppet_picture`) is the same rig around pictures: its face
as the image model painted it, and small patches over it for its closed eyes and its mouth
shapes. A picture enters only as an `<image>` whose href is a base64 JPEG or PNG `data:` URI
whose bytes are checked to be that picture, never a URL, an SVG or anything that loads or
runs, and a rig holds at most MAX_PICTURES.

`with_presenter` puts a puppet on any recipe page as a corner presenter, its mouth driven by the
narration lines the page plays: it reads each line's `<audio>` start from the page and its cues
from the manifest, so it needs no help from the recipe that built the page.

Pure: no I/O beyond reading the built-in rigs shipped beside this file.
"""

from __future__ import annotations

import base64
import binascii
import html as htmllib
import json
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from jbrain.video import page_root

JB_PUPPET_PATH = "vendor/jb-puppet.js"

MAX_RIG_BYTES = 640_000
MAX_ELEMENTS = 4000
MAX_DEPTH = 40
MAX_BLUR = 20.0
MAX_TEXT = 200
REQUIRED = ("head", "mouth", "eye-l", "eye-r")
# Parts that must move with the head when it nods.
ON_HEAD = ("mouth", "eye-l", "eye-r", "brow-l", "brow-r", "pupil-l", "pupil-r")
# Parts jb_puppet.js moves by setting their transform, which would throw away one of their own.
DRIVEN = ("head", "body", "eye-l", "eye-r", "pupil-l", "pupil-r", "brow-l", "brow-r")
# painted: a painted puppet's mouth is its own painted shapes, shown by the driver, not drawn.
MOUTH_STYLES = ("lips", "screen", "bars", "beak", "painted")
CORNERS = ("bottom_right", "bottom_left", "top_right", "top_left")

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK = "{http://www.w3.org/1999/xlink}href"

_ELEMENTS = frozenset(
    {
        "svg", "g", "defs", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
        "text", "tspan", "title", "desc", "linearGradient", "radialGradient", "stop",
        "clipPath", "mask", "use", "filter", "feGaussianBlur", "feOffset", "feFlood",
        "feComposite", "feMerge", "feMergeNode", "feColorMatrix", "feBlend", "feDropShadow",
        "image",
    }
)  # fmt: skip
_TEXT_ELEMENTS = frozenset({"text", "tspan", "title", "desc"})
_ATTRS = frozenset(
    {
        "id", "transform", "d", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
        "fx", "fy", "width", "height", "points", "viewBox", "preserveAspectRatio",
        "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity",
        "stroke-linecap", "stroke-linejoin",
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
        "stroke-linecap", "stroke-linejoin", "opacity", "stop-color",
        "stop-opacity", "font-size", "font-family", "font-weight", "font-style",
        "text-anchor", "visibility", "display",
    }
)  # fmt: skip
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
# A page key has no dash, so a key and a part's id can never join two ways into one name.
_KEY = re.compile(r"^[a-z][a-z0-9]{0,15}$")
# Ids jb_puppet.js gives its own mouth clip and glow; a rig may not take them.
_RESERVED = re.compile(r"^mclip", re.I)
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_COLOR_FN = re.compile(
    rf"^(?:rgb|rgba|hsl|hsla)\(\s*{_NUM}%?(?:\s*[,/\s]\s*{_NUM}%?){{2,3}}\s*\)$", re.I
)
_WORD = re.compile(r"^[a-zA-Z]{3,20}$")
_REF = re.compile(r"^url\(#([A-Za-z][A-Za-z0-9_-]{0,63})\)$")
_PAINT_REF = re.compile(r"^url\(#([A-Za-z][A-Za-z0-9_-]{0,63})\)(?:\s+(.+))?$")
_TRANSFORM = re.compile(
    rf"^(?:\s*(?:matrix|translate|scale|rotate|skewX|skewY)\(\s*{_NUM}(?:[\s,]+{_NUM}){{0,5}}"
    r"\s*\)\s*,?)+\s*$"
)
# Everything else is numbers, path letters, units and plain words: no parenthesis, colon,
# semicolon, slash or backslash, so no CSS function (image-set, blur, drop-shadow) and no URL.
_PLAIN = re.compile(r"^[A-Za-z0-9 .,#%+_-]*$")
_FONT = re.compile(r"""^[A-Za-z0-9 ,'"_-]*$""")
_PAINT = frozenset({"fill", "stroke", "stop-color", "flood-color"})
_REFS = frozenset({"mask", "clip-path", "filter"})
_DECL = re.compile(r"^\s*([a-zA-Z-]+)\s*:\s*(.+?)\s*$")
MAX_FILTERS = 8
MAX_PRIMITIVES = 8
MAX_FILTERED = 64
MAX_USES = 64
# A painted puppet's pictures (its face, its cutout, two closed eyes, seven mouth shapes, and
# for a waist-up one up to ten arm poses, each with its mask, and its cutout again for the
# face's patches), and what one may weigh decoded.
MAX_PICTURES = 32
MAX_PICTURE_BYTES = 100_000
# A picture's own size, read from its header: a tiny PNG can declare 20000 x 20000 and cost
# the browser gigabytes to decode. Painting makes 512.
MAX_PICTURE_SIDE = 1024
_PICTURE = re.compile(r"^data:image/(jpeg|png);base64,([A-Za-z0-9+/]+={0,2})$")
_MAGIC = {"jpeg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n"}
# A filter's region is its default (10% past the shape); a rig may not widen it.
_FILTER_DROP = frozenset({"x", "y", "width", "height", "filterUnits", "primitiveUnits"})
_FILTER_PRIMITIVES = frozenset(
    {"feGaussianBlur", "feOffset", "feFlood", "feComposite", "feMerge", "feColorMatrix",
     "feBlend", "feDropShadow"}
)  # fmt: skip
_COLOR_SAFE = re.compile(r"^(?:#[0-9a-fA-F]{3,8}|rgba?\(\s*[0-9.,\s%]{1,60}\))$")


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
    voice: str = "kokoro-am_michael"
    speed: float = 1.0
    locked: bool = False


# The speech service's curated Kokoro roster (deploy/tts-stt/tts_server.py
# CURATED_KOKORO_VOICES, pinned by a test): an id outside it would silently speak in the
# service's default voice instead.
VOICES: tuple[str, ...] = tuple(
    f"kokoro-{v}"
    for v in (
        "af_heart", "af_bella", "af_nicole", "af_aoede", "af_kore", "af_sarah", "af_sky",
        "af_nova", "af_alloy", "af_jessica", "af_river", "am_michael", "am_puck", "am_fenrir",
        "am_echo", "am_eric", "am_liam", "am_onyx", "am_adam", "am_santa", "bf_emma",
        "bf_isabella", "bf_alice", "bf_lily", "bm_george", "bm_fable", "bm_daniel", "bm_lewis",
    )
)  # fmt: skip
# Qwen3's speakers ("qwen3-ryan"; "qwen3-npu-ryan" saved while the NPU was offered) and the
# owner's cloned or designed voices ("qwen3-clone-<uuid>"): a puppet's mouth follows Rhubarb,
# which reads any voice's audio (owner, 2026-12-31: "Puppet voices need to be able to use the
# Qwen voices"). The speech service speaks an unknown Qwen3 speaker in Kokoro's default voice,
# never silence.
QWEN_VOICE = re.compile(
    r"^qwen3-(npu-)?([a-z_]{1,40}|clone-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$"
)
DEFAULT_VOICE = "kokoro-am_michael"
# A new puppet speaks in a Qwen3 speaker while the box has them: puppets and narrators lean on
# the newer engine, and everyday speech stays on Kokoro (owner, 2026-12-31: "things like
# puppets and narrators, we might have go through the new TTS engine"). The Kokoro voice the
# drawing picked says which: a man's or a woman's, the English speakers first.
QWEN_MEN = ("qwen3-ryan", "qwen3-aiden", "qwen3-dylan", "qwen3-eric", "qwen3-uncle_fu")
QWEN_WOMEN = ("qwen3-vivian", "qwen3-serena", "qwen3-ono_anna", "qwen3-sohee")


# The words that say a painted puppet is a woman or a girl, or a man or a boy. A painting has no
# voice of its own to pick, so it took Kokoro's default man's voice whoever it showed (owner,
# 2026-12-31: a voice "that matches the puppet"). The first one said wins: "a boy and his
# sister" is a boy.
_WOMAN = re.compile(
    r"\b(\w*wom[ae]n|\w*girls?|lad(y|ies)|female|(grand)?(mother|mom|mum|ma|mama)s?|grann(y|ies)|nana"
    r"|aunts?|nieces?|sisters?|daughters?|queens?|princess(es)?|wi(fe|ves)|brides?|nuns?"
    r"|witch(es)?|mermaids?|(actr|waitr|empr|host|duch|count|steward|seamstr|sorcer|godd|heir"
    r"|lion|tigr)ess(es)?|ballerinas?|heroines?|madam|mrs|gal"
    r"|she|her|hers|herself)\b",
    re.IGNORECASE,
)
_MAN = re.compile(
    # Not woman, human, German or Roman, which end in "man" too.
    r"\b(\w*(?<!wo)(?<!hu)(?<!ger)(?<!ro)m[ae]n|\w*boys?|guys?|male|(grand)?(father|dad|pa)s?|grandpa|uncles?|nephews?"
    r"|brothers?|sons?|kings?|princes?|knights?|husbands?|grooms?|monks?|wizards?|mermen|\w*gods?|heroes?"
    r"|mr|sir|he|him|his|himself)\b",
    re.IGNORECASE,
)
WOMANS_VOICE = "kokoro-af_heart"


def kokoro_for(who: str) -> str:
    """The Kokoro voice for a puppet that is `who`: a woman's when the words say a woman or a
    girl, else the default; a new puppet's Qwen3 speaker is then picked of the same kind."""
    woman, man = _WOMAN.search(who), _MAN.search(who)
    if woman is None or (man is not None and man.start() < woman.start()):
        return DEFAULT_VOICE
    return WOMANS_VOICE


def qwen_voice(kokoro: str, seed: int, roster: list[str]) -> str | None:
    """The Qwen3 speaker for a new puppet the drawing gave `kokoro`, picked by its seed among
    those the box has, or None when it has none of that kind."""
    kind = QWEN_WOMEN if kokoro.removeprefix("kokoro-")[1:2] == "f" else QWEN_MEN
    # The first two of each speak English best; the rest are spares when neither is there.
    picks = [v for v in kind[:2] if v in roster] or [v for v in kind if v in roster]
    return picks[seed % len(picks)] if picks else None


def voice_ok(voice: str) -> bool:
    """Whether a puppet can speak in `voice`: the Kokoro roster, or a Qwen3 voice."""
    # fullmatch: `$` alone lets a trailing newline through, which the table's check refuses.
    return voice in VOICES or QWEN_VOICE.fullmatch(voice) is not None


SPEED_RANGE = (0.7, 1.4)
NAME_MAX = 40
_MOUTH_DEFAULTS = {"line": "#3e2718", "fill": "#4a1616", "tongue": "#c9605a"}


def plain(value: object) -> str:
    """One line of text with no control or format characters: a NUL would fail Postgres, and a
    bidi override would flip how a name reads."""
    text = "".join(
        c for c in str(value) if not unicodedata.category(c).startswith("C") or c.isspace()
    )
    return " ".join(text.split())


def _clamp(value: object, low: float, high: float, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value != value:
        return fallback
    return round(min(high, max(low, float(value))), 3)


def checked_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """A puppet's fields other than its rig, from untrusted input (a model's answer, a stored
    row): a known mouth style with plain colors, a voice from the roster, speed and motion in
    range, and a plain short name. Out-of-range values are pulled in rather than refused, so a
    good drawing is never lost to a stray number."""
    mouth_in = raw.get("mouth")
    if not isinstance(mouth_in, dict):
        mouth_in = {}
    style = mouth_in.get("style")
    mouth = {"style": style if style in MOUTH_STYLES else "lips"}
    for key, fallback in _MOUTH_DEFAULTS.items():
        value = mouth_in.get(key)
        mouth[key] = value.strip() if isinstance(value, str) and is_color(value) else fallback
    motion_in = raw.get("motion")
    if not isinstance(motion_in, dict):
        motion_in = {}
    motion = {k: _clamp(motion_in.get(k), 0.0, 1.0, 0.5) for k in ("bob", "blink", "brow")}
    voice = raw.get("voice")
    if isinstance(voice, str) and not voice.startswith(("kokoro-", "qwen3-")):
        voice = f"kokoro-{voice}"
    name = plain(raw.get("name") or "")[:NAME_MAX] or "New puppet"
    return {
        "name": name,
        "mouth": mouth,
        "motion": motion,
        "voice": voice if isinstance(voice, str) and voice_ok(voice) else DEFAULT_VOICE,
        "speed": _clamp(raw.get("speed"), *SPEED_RANGE, 1.0),
    }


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
            voice="kokoro-am_michael",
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
            voice="kokoro-af_bella",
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


def is_color(value: object) -> bool:
    """A color a mouth may be drawn in: hex, rgb() or rgba(), nothing that can carry markup."""
    return isinstance(value, str) and bool(_COLOR_SAFE.match(value.strip()))


def _color(value: str) -> bool:
    return bool(_HEX.match(value) or _COLOR_FN.match(value) or _WORD.match(value))


def _value(name: str, value: str, refs: list[str]) -> str:
    """`value` for attribute `name`, checked against that attribute's own grammar, with any
    `url(#id)` it points at added to `refs`."""
    value = " ".join(value.split())
    if len(value) > 20_000:
        raise RigError(f"The rig's {name} attribute is too long.")
    if name in _PAINT:
        ref = _PAINT_REF.match(value)
        if ref is not None:
            if ref.group(2) is not None and not _color(ref.group(2)):
                raise RigError(f"The rig's {name} has a fallback that is not a color.")
            refs.append(ref.group(1))
            return value
        if not _color(value):
            raise RigError(f"The rig's {name} must be a color, none, or url(#part).")
        return value
    if name in _REFS:
        ref = _REF.match(value)
        if ref is not None:
            refs.append(ref.group(1))
            return value
        if value != "none":
            raise RigError(f"The rig's {name} must be none or url(#part).")
        return value
    if name in ("transform", "gradientTransform"):
        if not _TRANSFORM.match(value):
            raise RigError(f"The rig's {name} must be plain transforms like translate(1 2).")
        return value
    if name == "font-family":
        if not _FONT.match(value):
            raise RigError("The rig's font-family must be plain font names.")
        return value
    if not _PLAIN.match(value):
        raise RigError(f"The rig's {name} attribute holds something a rig may not.")
    return value


def _picture(value: str | None) -> str | None:
    """An `<image>` href: a base64 JPEG or PNG whose own bytes say it is one, else None and
    the element is dropped, as every other unsafe element is. An SVG picture could carry
    script, and a URL would load from outside the rig."""
    m = _PICTURE.match((value or "").strip())
    if m is None:
        return None
    if len(m.group(2)) > -(-MAX_PICTURE_BYTES // 3) * 4:
        raise RigError(f"A picture in the rig is over {MAX_PICTURE_BYTES // 1000} KB.")
    try:
        data = base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError):
        return None
    if not data.startswith(_MAGIC[m.group(1)]):
        return None
    size = _png_size(data) if m.group(1) == "png" else _jpeg_size(data)
    if size is None:
        return None
    if max(size) > MAX_PICTURE_SIDE or min(size) < 1:
        raise RigError(f"A picture in the rig is over {MAX_PICTURE_SIDE} pixels a side.")
    return f"data:image/{m.group(1)};base64,{m.group(2)}"


def _png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """The first start-of-frame's height and width, walking the marker segments. A JPEG
    whose segments don't lead to one is not a picture this rig keeps."""
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = int.from_bytes(data[i + 2 : i + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if i + 9 > len(data):
                return None
            h = int.from_bytes(data[i + 5 : i + 7], "big")
            w = int.from_bytes(data[i + 7 : i + 9], "big")
            return w, h
        if length < 2:
            return None
        i += 2 + length
    return None


def _style(value: str, refs: list[str]) -> str:
    kept: list[str] = []
    for decl in value.split(";"):
        m = _DECL.match(decl)
        if m is None or m.group(1).lower() not in _STYLE_PROPS:
            continue
        prop = m.group(1).lower()
        kept.append(f"{prop}:{_value(prop, m.group(2), refs)}")
    return ";".join(kept)


def _attrs(tag: str, raw: dict[str, str], refs: list[str], *, root: bool) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in raw.items():
        if name == _XLINK:
            name = "href"
        if name.startswith("{") or name not in _ATTRS:
            continue
        # The root is laid out as CSS by the page around it: a transform, filter or mask
        # there reaches past the rig's own box, so it keeps its viewBox alone.
        if root and name != "viewBox":
            continue
        if tag == "filter" and name in _FILTER_DROP:
            continue
        if name == "href" and tag == "image":
            # Checked to be a picture by _walk before the element was kept.
            out[name] = _picture(value) or ""
            continue
        if name == "href":
            if tag != "use" or not value.startswith("#") or not _ID.match(value[1:]):
                raise RigError("A rig's <use> may only point at its own parts, like #leaf.")
            refs.append(value[1:])
            out[name] = value
            continue
        if name == "id":
            if not _ID.match(value):
                raise RigError(f"The rig id {value[:40]!r} is not a plain name.")
            if _RESERVED.match(value):
                raise RigError(f"The rig id {value} is reserved for the puppet's mouth.")
        if name == "style":
            cleaned = _style(value, refs)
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
        out[name] = _value(name, value, refs)
    return out


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    text: str = ""
    children: list[_Node] = field(default_factory=list)
    tail: str = ""
    refs: list[str] = field(default_factory=list)


def _walk(el: ET.Element, depth: int, count: list[int]) -> _Node | None:
    tag = _local(el.tag)
    if tag not in _ELEMENTS:
        return None
    if tag == "image" and _picture(el.attrib.get("href") or el.attrib.get(_XLINK)) is None:
        return None
    count[0] += 1
    if count[0] > MAX_ELEMENTS:
        raise RigError(f"The rig has over {MAX_ELEMENTS} elements; simplify it.")
    if depth > MAX_DEPTH:
        raise RigError(f"The rig nests deeper than {MAX_DEPTH}; flatten it.")
    refs: list[str] = []
    node = _Node(tag, _attrs(tag, dict(el.attrib), refs, root=depth == 0), refs=refs)
    if tag in _TEXT_ELEMENTS:
        node.text = (el.text or "")[:MAX_TEXT]
    for child in el:
        kept = _walk(child, depth + 1, count)
        if kept is not None:
            if tag in _TEXT_ELEMENTS:
                kept.tail = (child.tail or "")[:MAX_TEXT]
            node.children.append(kept)
    return node


_URL_REF = re.compile(r"url\(#([A-Za-z][A-Za-z0-9_-]{0,63})\)")


def _write(node: _Node, rename: dict[str, str] | None = None) -> str:
    attrs = []
    for name, value in node.attrs.items():
        if rename is not None:
            if name == "id":
                value = rename[value]
            elif name == "href" and value.startswith("#"):
                value = "#" + rename[value[1:]]
            else:
                value = _URL_REF.sub(lambda m: f"url(#{rename[m.group(1)]})", value)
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


def _nodes(node: _Node) -> list[_Node]:
    out = [node]
    for child in node.children:
        out.extend(_nodes(child))
    return out


def _ids(node: _Node, into: dict[str, list[str]], path: list[str]) -> None:
    ident = node.attrs.get("id")
    if ident is not None:
        if ident in into:
            raise RigError(f"Two parts of the rig are both named {ident}.")
        into[ident] = list(path)
    for child in node.children:
        _ids(child, into, [*path, ident or ""])


def _check_cost(root: _Node, by_id: dict[str, _Node]) -> None:
    """What the rig costs to draw, not just to store. Every reference is drawn again where
    it is used: a <use> copy, a mask or clip path (each a whole drawing), a filter, so a
    part's cost takes in everything it points at. Nested masks multiply, which is why a
    plain element count is not enough."""
    every = _nodes(root)
    uses = [n for n in every if n.tag == "use"]
    if len(uses) > MAX_USES:
        raise RigError(f"The rig has over {MAX_USES} <use> copies; draw the parts instead.")
    for use in uses:
        copied = _nodes(by_id[use.attrs["href"][1:]])
        if any(n.tag == "use" for n in copied):
            raise RigError("A rig's <use> may not copy something that itself uses a copy.")
        if any(n.tag == "image" for n in copied):
            raise RigError("A rig's <use> may not copy a picture.")
    # A mask or clip is drawn again for every shape that uses it, a picture in it with it. A
    # painted puppet's cutout is the one exception: a mask that is a single picture and nothing
    # else, used by one part, costs one more picture drawn once (docs/plans/PUPPETS_PLAN.md P4).
    for n in every:
        if n.tag not in ("mask", "clipPath") or not any(m.tag == "image" for m in _nodes(n)):
            continue
        ident = n.attrs.get("id", "")
        users = sum(m.refs.count(ident) for m in every) if ident else 0
        alone = n.tag == "mask" and [c.tag for c in n.children] == ["image"]
        if not alone or users > 1:
            raise RigError(
                "A rig's mask or clip path may not hold a picture, except one mask that is a"
                " single picture used once."
            )
    if sum(1 for n in every if n.tag == "image") > MAX_PICTURES:
        raise RigError(f"A rig holds at most {MAX_PICTURES} pictures.")
    filters = [n for n in every if n.tag == "filter"]
    if len(filters) > MAX_FILTERS:
        raise RigError(f"The rig has over {MAX_FILTERS} filters.")
    for f in filters:
        if sum(1 for n in _nodes(f) if n.tag in _FILTER_PRIMITIVES) > MAX_PRIMITIVES:
            raise RigError(f"A filter in the rig has over {MAX_PRIMITIVES} steps.")

    memo: dict[int, tuple[int, int, int]] = {}
    busy: set[int] = set()

    def cost(node: _Node) -> tuple[int, int, int]:
        key = id(node)
        if key in memo:
            return memo[key]
        if key in busy:
            raise RigError("A part of the rig points back at itself.")
        if len(busy) > 2 * MAX_DEPTH:
            raise RigError("The rig's parts point at each other too many levels deep.")
        busy.add(key)
        drawn = 1
        filtered = int("filter" in node.attrs or "filter:" in node.attrs.get("style", ""))
        pictures = int(node.tag == "image")
        # A mask or clip is drawn where it is used, not where it is written, so its pictures
        # count through each reference and not as a child: a cutout reached through copies or
        # another mask counts once per copy.
        parts = [(c, c.tag not in ("mask", "clipPath")) for c in node.children]
        for part, counted in [*parts, *((by_id[ref], True) for ref in node.refs)]:
            d, f, p = cost(part)
            drawn, filtered = drawn + d, filtered + f
            if counted:
                pictures += p
            if drawn > MAX_ELEMENTS:
                raise RigError(
                    f"The rig draws over {MAX_ELEMENTS} shapes with its copies and masks;"
                    " simplify it."
                )
        busy.discard(key)
        memo[key] = drawn, filtered, pictures
        return drawn, filtered, pictures

    _drawn, filtered, pictures = cost(root)
    if filtered > MAX_FILTERED:
        raise RigError(f"Over {MAX_FILTERED} parts of the rig are filtered; filter a group.")
    if pictures > MAX_PICTURES:
        raise RigError(f"The rig draws over {MAX_PICTURES} pictures with its copies and masks.")


def _checked(svg: str) -> tuple[_Node, dict[str, list[str]]]:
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
    by_id = {n.attrs["id"]: n for n in _nodes(node) if "id" in n.attrs}
    for part in DRIVEN:
        if part in by_id and "transform" in by_id[part].attrs:
            raise RigError(
                f"The rig's {part} has its own transform, which the puppet replaces as it"
                " moves; put it on a <g> around the part instead."
            )
    if by_id["mouth"].tag != "rect":
        raise RigError("The rig's mouth must be a <rect> marking where the mouth goes.")
    for n in _nodes(node):
        for ref in n.refs:
            if ref not in by_id:
                raise RigError(f"The rig points at #{ref}, which it does not have.")
    _check_cost(node, by_id)
    return node, seen


_EYE_PART = re.compile(
    r'<image id="eye-[lr]"[^>]*?\sy="(-?[\d.]+)"[^>]*?\sheight="([\d.]+)"[^>]*>(?:</image>)?'
)
_MOUTH_RECT = re.compile(r'<rect id="mouth"[^>]*?\sy="(-?[\d.]+)"')


_HREF = re.compile(r'href="[^"]*"')
# One clear pixel, so an emptied eye shows nothing when the blink shows it.
_CLEAR = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAA"
    "BQABpfZFQAAAAABJRU5ErkJggg=="
)


def mend_rig(rig: str) -> str:
    """A painted rig with its blink taken out when the blink sits on the mouth. Puppets
    painted before the eyes were checked against the mouth had a blink read off a mustache the
    blink edit took away, which flashed a bare-lipped patch at rest (owner, 2026-12-31: "At
    rest the puppet keeps on flashing"); one that never blinks is better than that, and a
    repaint makes it a real blink."""
    mouth = _MOUTH_RECT.search(rig)
    eyes = list(_EYE_PART.finditer(rig))
    if mouth is None or not eyes:
        return rig
    # The patches are cut 12 px wider than the eyes, and the mouth rect 14 px over the mouth:
    # an eye whose own bottom reaches the mouth is no eye.
    top = float(mouth.group(1)) + 14
    if not any(float(e.group(1)) + float(e.group(2)) - 12 > top for e in eyes):
        return rig
    # Emptied, not removed: every rig carries its eyes, and a repaint reads them back.
    return _EYE_PART.sub(lambda e: _HREF.sub(f'href="{_CLEAR}"', e.group(0)), rig)


def sanitize_rig(svg: str) -> str:
    """The rig as safe SVG with its required parts checked (§2), or RigError with why."""
    node, _ = _checked(svg)
    out = _write(node)
    # Writing it out normalizes quoting and can lengthen it: the stored copy is capped too.
    if len(out) > MAX_RIG_BYTES:
        raise RigError(f"The rig is over {MAX_RIG_BYTES // 1000} KB; simplify it.")
    return out


def rig_for_page(svg: str, key: str) -> str:
    """The rig sanitized again and ready to inline: every id and reference prefixed with
    `key`, so two puppets on one page never share a part, and the root named `key`."""
    if not _KEY.match(key):
        raise RigError("A puppet's key must be a short lowercase name.")
    node, seen = _checked(svg)
    rename = {ident: f"{key}-{ident}" for ident in seen}
    body = _write(node, rename)
    return (
        f'<svg xmlns="{_SVG_NS}" id="{key}" width="100%" height="100%"'
        ' preserveAspectRatio="xMidYMax meet"' + body[len("<svg") :]
    )


# ---------------------------------------------------------------------------------------------
# On a page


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


def is_body_rig(rig: str) -> bool:
    """A waist-up puppet's rig (`puppet_body`), stored or prefixed for a page."""
    return 'id="figure"' in rig or '-figure"' in rig


def _box_at(puppet: Puppet, corner: str) -> str:
    """Where a presenter's box goes: its corner, 2% in. A waist-up puppet's body runs off the
    frame's bottom edge like a TV medium shot (owner, 2027-01-01: "so it doesn't look like it's
    on a table"), so it stands on that edge in whichever corner's side it was given."""
    vert, horiz = corner.split("_")
    if is_body_rig(puppet.rig):
        return f"bottom:0;{horiz}:2%"
    return f"{vert}:2%;{horiz}:2%"


def spoken_lines(page: str, manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Each narration line the page plays, with its start, length, the manifest's mouth cues
    and its scripted arm gestures: `[{start, dur, cues: [[start, end, shape], ...],
    gestures: [[start, name], ...]}]`, gestures only on a line that has them."""
    cues_by_name: dict[str, list[list[Any]]] = {}
    moves_by_name: dict[str, list[list[Any]]] = {}
    for line in (manifest or {}).get("narration") or []:
        if not isinstance(line, dict) or not isinstance(line.get("name"), str):
            continue
        cues = [
            [c["start"], c["end"], c["value"]]
            for c in line.get("mouth") or []
            if isinstance(c, dict)
            and {"start", "end", "value"} <= c.keys()
            and _number(c["start"]) is not None
        ]
        cues_by_name[line["name"]] = cues
        moves_by_name[line["name"]] = [
            [g["start"], g["gesture"]]
            for g in line.get("gestures") or []
            if isinstance(g, dict)
            and _number(g.get("start")) is not None
            and isinstance(g.get("gesture"), str)
        ]
    out: list[dict[str, Any]] = []
    for tag in page_root.tags(page):
        if tag.name != "audio":
            continue
        attrs = tag.attrs
        if attrs.get("data-scene") != "narration" and attrs.get("data-audio-group") != "voiceover":
            continue
        name = attrs.get("data-asset") or attrs.get("src", "").removeprefix("assets/")
        start, dur = _number(attrs.get("data-start")), _number(attrs.get("data-duration"))
        if start is None or dur is None or dur <= 0:
            continue
        # jb_puppet.js finds a cue by binary search, so they go in time order.
        cues = sorted(cues_by_name.get(name, []), key=lambda c: float(c[0]))
        entry: dict[str, Any] = {"start": round(start, 3), "dur": round(dur, 3), "cues": cues}
        if moves := sorted(moves_by_name.get(name, []), key=lambda g: float(g[0])):
            entry["gestures"] = moves
        out.append(entry)

    return out


def is_saved_id(value: object) -> bool:
    """A saved puppet's id as the table writes it. Only that spelling is looked up: Python
    reads `urn:uuid:` and braced forms Postgres refuses."""
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def unknown_puppet(key: object) -> str:
    """Why a puppet a page names is not one, for the model to act on."""
    if is_saved_id(key):
        return (
            f"There is no saved puppet {key} any more (a draft goes a day after it was drawn);"
            " call puppets for the ids there are."
        )
    return (
        f"The puppet must be {' or '.join(builtins())}, or a saved puppet's id from the puppets"
        " tool."
    )


def wanted(raw: object) -> str | None:
    """The puppet a `presenter` param names, before it is checked: what the caller looks up
    among the owner's saved puppets to hand in as `cast`."""
    if isinstance(raw, dict):
        raw = raw.get("puppet")
    return raw if isinstance(raw, str) else None


def presenter_spec(
    raw: object, cast: Mapping[str, Puppet] | None = None
) -> tuple[Puppet, str, float]:
    """(puppet, corner, size) from a recipe's `presenter` param, or a sentence why not.
    `cast` is the owner's saved puppets the caller looked up, by id, beside Tom and Scout."""
    if isinstance(raw, str):
        raw = {"puppet": raw}
    if not isinstance(raw, dict):
        raise PresenterError('presenter must be an object, e.g. {"puppet": "tom"}.')
    unknown = sorted(k for k in raw if k not in ("puppet", "corner", "size"))
    if unknown:
        raise PresenterError(
            f"presenter does not take {', '.join(unknown)}; it takes puppet, corner and size."
        )
    names = {**(cast or {}), **builtins()}
    key = raw.get("puppet")
    if key not in names:
        raise PresenterError(unknown_puppet(key))
    corner = raw.get("corner", "bottom_right")
    if corner not in CORNERS:
        raise PresenterError(f"presenter's corner must be one of {', '.join(CORNERS)}.")
    size = raw.get("size", 0.38)
    if isinstance(size, bool) or not isinstance(size, int | float) or not 0.15 <= size <= 0.7:
        raise PresenterError("presenter's size is its height as a share of the frame, 0.15 to 0.7.")
    return names[str(key)], str(corner), float(size)


_SCRIPT_UNSAFE = {
    "<": "\\u003c",
    ">": "\\u003e",
    "&": "\\u0026",
    "\u2028": "\\u2028",
    "\u2029": "\\u2029",
}
_ROOT_SECONDS = re.compile(r'<div id="root"[^>]*?\sdata-duration="([0-9.]+)"')


def _root_seconds(page: str) -> str:
    found = _ROOT_SECONDS.search(page)
    return found.group(1) if found else "0"


def mount_script(
    puppet: Puppet, key: str, lines: list[dict[str, Any]], duration: float | None = None
) -> str:
    bad = [
        k for k in ("line", "fill", "tongue") if k in puppet.mouth and not is_color(puppet.mouth[k])
    ]
    if bad or puppet.mouth.get("style", "lips") not in MOUTH_STYLES:
        raise RigError("A puppet's mouth needs a known style and plain colors.")
    spec = {
        "key": key,
        "duration": duration,
        "mouth": puppet.mouth,
        "motion": puppet.motion,
        "seed": puppet.seed,
        "lines": lines,
    }
    # Nothing in the data can end the <script> or open a comment in it.
    data = json.dumps(spec, separators=(",", ":"))
    for ch, esc in _SCRIPT_UNSAFE.items():
        data = data.replace(ch, esc)
    return f"if(window.JBPuppet)JBPuppet.mount(tl,{data});\n"


def place(page: str, markup: str, script: str) -> str:
    """`markup` before the page's fade-out, the helper's tag in its head, and `script` just
    before the timeline is handed to the renderer, after the recipe's own drawing is set up."""
    # The shell's own markers are the last ones on the page: anything the model wrote (a
    # title, a caption) comes before them. Spliced from the end, so no offset goes stale.
    fin = page.rfind('<div id="fin"></div>')
    at = page.rfind(_TIMELINE + "\n</script>")
    head = _HEAD_END.search(page)
    if fin < 0 or at < fin or head is None or head.start() > fin:
        raise PresenterError("A presenter goes only on a recipe's page.")
    page = page[:at] + script + page[at:]
    page = page[:fin] + markup + page[fin:]
    if JB_PUPPET_PATH not in page[: head.start()]:
        tag = f'<script src="{JB_PUPPET_PATH}"></script>\n'
        page = page[: head.start()] + tag + page[head.start() :]
    return page


def _landmarks(page: str) -> tuple[int, int, int]:
    """(the composition root's own `</div>`, the first `</head>`, the last `</body>`) as the
    browser reads the page, each -1 when missing. Walked tag by tag, so a `</div>` in a value,
    a comment, a script string or a textarea is never counted."""
    root = page_root.find_root(page)
    close = head = body = -1
    depth = 0
    for tag in page_root.tags(page):
        if tag.name == "/head" and head < 0:
            head = tag.start
        elif tag.name == "/body":
            body = tag.start
        if root is None or tag.start < root.start or close >= 0:
            continue
        if tag.name == "div":
            depth += 1
        elif tag.name == "/div":
            depth -= 1
            if depth == 0:
                close = tag.start
    if root is not None and not root.tag.lower().startswith("<div"):
        close = -1
    return close, head, body


def add_presenter(
    page: str,
    raw: object,
    manifest: dict[str, Any] | None,
    cast: Mapping[str, Puppet] | None = None,
) -> str:
    """A puppet presenting on any video page, recipe-made or written by hand, talking over its
    voiceover lines. On a hand-written page the box goes last inside the composition root, so
    it draws over the page's own scenes, and the mount runs after the page's scripts, on the
    timeline the page hands the renderer."""
    if 'data-scene="presenter"' in page:
        raise PresenterError("This page already has a presenter.")
    if page.rfind(_TIMELINE + "\n</script>") > page.rfind('<div id="fin"></div>') >= 0:
        return with_presenter(page, raw, manifest, cast)
    puppet, corner, size = presenter_spec(raw, cast)
    check_voice(puppet, (manifest or {}).get("narration"), page)
    lines = spoken_lines(page, manifest)
    if not lines:
        raise PresenterError(
            "A presenter speaks the narration: give the page its voiceover lines first (each"
            ' <audio data-audio-group="voiceover">).'
        )
    root = page_root.find_root(page)
    close, head, body = _landmarks(page)
    if root is None or close < 0 or head < 0 or head > close or body < close:
        raise PresenterError(
            "A presenter needs a <head>, and the composition root as a <div> closed before </body>."
        )
    if "__timelines" not in page:
        raise PresenterError(
            "A presenter moves on the page's paused timeline: hand it to the renderer as"
            " window.__timelines.main first."
        )
    seconds = root.seconds()
    key = "pp1"
    # No z-index: last in the root, it draws over the page's scenes, and a fade the page
    # stacks above them still covers it.
    box = (
        f'<div class="pp" data-scene="presenter" data-text="{htmllib.escape(puppet.name)}"'
        f' data-start="0" data-duration="{seconds or 0:g}"'
        f' style="position:absolute;{_box_at(puppet, corner)};height:{size * 100:.1f}%;'
        f'aspect-ratio:0.85;max-width:96%;pointer-events:none">'
        f"{rig_for_page(puppet.rig, key)}</div>"
    )
    mount = mount_script(puppet, key, lines, seconds)
    # A page that hands over its timeline once the document is parsed gets the puppet then.
    script = (
        "<script>(function(go){var t=function(){return window.__timelines&&"
        "window.__timelines.main};if(t())go(t());else document.addEventListener("
        '"DOMContentLoaded",function(){if(t())go(t())})})(function(tl){'
        + mount.strip()
        + "});</script>\n"
    )
    # Spliced from the end, so the earlier offsets stay true.
    page = page[:body] + script + page[body:]
    page = page[:close] + box + page[close:]
    if JB_PUPPET_PATH not in page[:head]:
        tag = f'<script src="{JB_PUPPET_PATH}"></script>\n'
        page = page[:head] + tag + page[head:]
    return page


def check_voice(
    puppet: Puppet, narration: list[dict[str, Any]] | None, page: str | None = None
) -> None:
    """Refuse a puppet speaking narration spoken in another voice: a puppet always talks in its
    own (owner, 2026-12-31: "Puppets should always use their own voice"). Lines from before
    narration said its voice pass, as nothing says they differ."""
    voices = {
        line["voice"]
        for line in narration or []
        if isinstance(line, dict)
        and isinstance(line.get("voice"), str)
        # Only the lines the page plays are the puppet's; the chat may hold others.
        and (page is None or f"assets/{line.get('name')}" in page)
    }
    if voices and voices != {puppet.voice}:
        raise PresenterError(
            f"These narration lines were spoken in another voice, and {puppet.name} speaks in"
            f" its own: gather them again with video_assets, keep: false, everything else again"
            f" and voice_of: {puppet.key!r}."
        )


def with_presenter(
    page: str,
    raw: object,
    manifest: dict[str, Any] | None,
    cast: Mapping[str, Puppet] | None = None,
) -> str:
    """The recipe page with a puppet presenting in a corner, talking over its narration."""
    puppet, corner, size = presenter_spec(raw, cast)
    check_voice(puppet, (manifest or {}).get("narration"), page)
    lines = spoken_lines(page, manifest)
    if not lines:
        raise PresenterError("A presenter speaks the narration, and this video has none.")
    key = "pp1"
    # No z-index: placed last before the fade-out, it stacks over the recipe and under #fin.
    box = (
        f'<div class="pp" data-scene="presenter" data-text="{htmllib.escape(puppet.name)}"'
        f' data-start="0" data-duration="{_root_seconds(page)}"'
        f' style="position:absolute;{_box_at(puppet, corner)};height:{size * 100:.1f}%;'
        f'aspect-ratio:0.85;max-width:96%;pointer-events:none">'
        f"{rig_for_page(puppet.rig, key)}</div>"
    )
    return place(page, box, mount_script(puppet, key, lines))
