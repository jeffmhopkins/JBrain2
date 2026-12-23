"""A video page's composition root: the first element carrying `data-composition-id`, and the
length and size it declares.

One reader for every module that needs them (the render layer's follow limit and checks,
check_video's report, make_video's size, the mix and the track the recipes add). Six regexes
used to do this and disagreed: one took only double quotes, another single quotes too, and
none skipped a root left in a comment, so a page could lint as one length, render as
another and be refused as a third. HTML lets a value be double-quoted, single-quoted or bare,
and this reads all three, as the browser HyperFrames renders in does.
"""

from __future__ import annotations

import html as htmlmod
import math
import re
from dataclasses import dataclass

# Markup the browser never shows: a root found inside one is not the page's.
_INERT = re.compile(r"<!--.*?-->|<template\b.*?</template\s*>", re.IGNORECASE | re.DOTALL)
# A start tag holding the attribute, quote-aware so a `>` or the name inside a value is text.
_ROOT = re.compile(
    r"""<[A-Za-z][\w-]*(?:"[^"]*"|'[^']*'|[^>"'])*?\sdata-composition-id\b"""
    r"""(?:"[^"]*"|'[^']*'|[^>"'])*>""",
    re.IGNORECASE,
)
_QUOTED = re.compile(r""""[^"]*"|'[^']*'""")
_ATTR = re.compile(r"""\s([\w:.-]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?""")
_INT = re.compile(r"^\d{1,6}$")


def visible(page: str) -> str:
    """`page` with comments and templates blanked to spaces, so offsets still index the page."""
    return _INERT.sub(lambda m: " " * len(m.group(0)), page)


def _blank(tag: str) -> str:
    return _QUOTED.sub(lambda m: m.group(0)[0] + " " * (len(m.group(0)) - 2) + m.group(0)[-1], tag)


def _spans(tag: str) -> list[tuple[str, int, int, str]]:
    """(lower-cased name, start, end, unescaped value) per attribute. Names are read from a
    copy with every quoted value blanked, so text inside one is never taken for a name."""
    blank = _blank(tag)
    head = re.match(r"<[\w-]*", blank)
    out = []
    for m in _ATTR.finditer(blank, head.end() if head else 0):
        raw = tag[m.start(2) : m.end(2)] if m.group(2) else ""
        # Unquoted, as in `data-width=1920/>`, the slash closes the tag.
        raw = raw[1:-1] if raw[:1] in ("'", '"') else raw.rstrip("/")
        out.append((m.group(1).lower(), m.start(), m.end(), htmlmod.unescape(raw)))
    return out


def attrs(tag: str) -> dict[str, str]:
    """A start tag's attributes, name -> value ('' for a bare one); the first of a repeated
    name wins, as in the browser."""
    out: dict[str, str] = {}
    for name, _, _, value in _spans(tag):
        out.setdefault(name, value)
    return out


@dataclass(frozen=True)
class Root:
    start: int
    end: int
    tag: str
    attrs: dict[str, str]

    def seconds(self) -> float | None:
        """The declared `data-duration`; None when missing or not a finite number."""
        try:
            value = float(self.attrs.get("data-duration", "").strip())
        except ValueError:
            return None
        return value if math.isfinite(value) and value >= 0 else None

    def size(self) -> tuple[int, int] | None:
        """The declared `data-width` x `data-height` in whole pixels; None unless both are."""
        w = self.attrs.get("data-width", "").strip()
        h = self.attrs.get("data-height", "").strip()
        if not (_INT.match(w) and _INT.match(h)):
            return None
        return int(w), int(h)


def find_root(page: str) -> Root | None:
    match = _ROOT.search(visible(page))
    if match is None:
        return None
    tag = page[match.start() : match.end()]
    return Root(match.start(), match.end(), tag, attrs(tag))


def declared_seconds(page: str) -> float | None:
    root = find_root(page)
    return root.seconds() if root is not None else None


def declared_size(page: str) -> tuple[int, int] | None:
    root = find_root(page)
    return root.size() if root is not None else None


def _number(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


_CANONICAL = ("data-composition-id", "data-duration", "data-width", "data-height")


def canonical_root(page: str) -> str:
    """`page` with its root's id, length and size written double-quoted, the rest as written.
    The sidecar reads the length for its timeout and its 900 s cap with a double-quote-only
    pattern, so a page that wrote `data-duration='600'` would get a one-minute timeout there."""
    root = find_root(page)
    if root is None:
        return page
    values = {"data-composition-id": root.attrs["data-composition-id"]}
    if (seconds := root.seconds()) is not None:
        values["data-duration"] = _number(seconds)
    if (size := root.size()) is not None:
        values["data-width"], values["data-height"] = str(size[0]), str(size[1])
    tag = root.tag
    for name, start, end, _ in reversed(_spans(tag)):
        if name in _CANONICAL:
            tag = tag[:start] + tag[end:]
    name_end = re.match(r"<[\w-]+", tag)
    at = name_end.end() if name_end else 1
    written = "".join(f' {k}="{htmlmod.escape(v, quote=True)}"' for k, v in values.items())
    return page[: root.start] + tag[:at] + written + tag[at:] + page[root.end :]
