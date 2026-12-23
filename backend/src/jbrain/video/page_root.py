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
from collections.abc import Iterator
from dataclasses import dataclass, field

# Markup the browser never shows: a root found inside one is not the page's. Each is found
# and closed with a plain search, never one backtracking pattern: a lazy `.*?` up to the close
# rescanned the rest of the page from every unclosed opener (16 000 `<!--` took 4.9 s).
_INERT_OPEN = re.compile(r"<!--|<template\b", re.IGNORECASE)
_TEMPLATE_CLOSE = re.compile(r"</template\s*>", re.IGNORECASE)
_TAG_OPEN = re.compile(r"<[A-Za-z]")
_TAG_STOP = re.compile(r"""[>"']""")
_ROOT_NAME = "data-composition-id"
_ATTR = re.compile(r""""[^"]*"|'[^']*'|\s([\w:.-]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?""")
_INT = re.compile(r"^\d{1,6}$")


def visible(page: str) -> str:
    """`page` with comments and templates blanked to spaces, so offsets still index the page.
    One left open runs to the end, as in the browser."""
    out, at = [], 0
    while (m := _INERT_OPEN.search(page, at)) is not None:
        if m.group(0) == "<!--":
            close = page.find("-->", m.end())
            end = len(page) if close < 0 else close + 3
        else:
            shut = _TEMPLATE_CLOSE.search(page, m.end())
            end = len(page) if shut is None else shut.end()
        out += [page[at : m.start()], " " * (end - m.start())]
        at = end
    out.append(page[at:])
    return "".join(out)


def _tags(text: str) -> Iterator[tuple[int, int]]:
    """(start, end) of each start tag in `text`, a quoted value's `>` taken for text. Every
    character is read at most twice: a quote that never closes is the last of its kind, so its
    tag is passed over from there and no later search runs to the end again."""
    at = 0
    while (m := _TAG_OPEN.search(text, at)) is not None:
        i = m.end()
        while True:
            stop = _TAG_STOP.search(text, i)
            if stop is None:
                return
            ch = stop.group(0)
            if ch == ">":
                yield m.start(), stop.end()
                at = stop.end()
                break
            close = text.find(ch, stop.end())
            if close < 0:
                at = stop.end()
                break
            i = close + 1


def _spans(tag: str) -> list[tuple[str, int, int, str]]:
    """(lower-cased name, start, end, unescaped value) per attribute. A quoted run outside
    any value is stepped over whole, so text inside one is never taken for a name."""
    head = re.match(r"<[\w-]*", tag)
    out = []
    for m in _ATTR.finditer(tag, head.end() if head else 0):
        if m.group(1) is None:
            continue
        raw = m.group(2) or ""
        # Unquoted, as in `data-width=1920/>`, the slash closes the tag.
        raw = raw[1:-1] if raw[:1] in ("'", '"') else raw.rstrip("/")
        out.append((m.group(1).lower(), m.start(), m.end(), htmlmod.unescape(raw)))
    return out


def attrs(tag: str) -> dict[str, str]:
    """A start tag's attributes, name -> value ('' for a bare one); the first of a repeated
    name wins, as in the browser."""
    return _attrs_of(_spans(tag))


def _attrs_of(spans: list[tuple[str, int, int, str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, _, _, value in spans:
        out.setdefault(name, value)
    return out


@dataclass(frozen=True)
class Root:
    start: int
    end: int
    tag: str
    attrs: dict[str, str]
    spans: list[tuple[str, int, int, str]] = field(repr=False, compare=False)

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
    for start, end in _tags(visible(page)):
        tag = page[start:end]
        # Read by name, so `data-composition-id-ref` alone is no root.
        if _ROOT_NAME not in tag.lower():
            continue
        spans = _spans(tag)
        if _ROOT_NAME in (found := _attrs_of(spans)):
            return Root(start, end, tag, found, spans)
    return None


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
    # Re-quoted only: a value that does not parse ships as written, for check_video to flag,
    # rather than leaving the page with no length or size at all.
    values = {k: root.attrs[k] for k in _CANONICAL if k in root.attrs}
    if (seconds := root.seconds()) is not None:
        values["data-duration"] = _number(seconds)
    kept, at = [], 0
    for name, start, end, _ in root.spans:
        if name in _CANONICAL:
            kept.append(root.tag[at:start])
            at = end
    tag = "".join(kept) + root.tag[at:]
    name_end = re.match(r"<[\w-]+", tag)
    at = name_end.end() if name_end else 1
    written = "".join(f' {k}="{htmlmod.escape(v, quote=True)}"' for k, v in values.items())
    return page[: root.start] + tag[:at] + written + tag[at:] + page[root.end :]
