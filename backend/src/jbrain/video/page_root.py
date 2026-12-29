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
_MARKUP = re.compile(r"<(?:!--|[A-Za-z]|/|!|\?)")
_TAG_NAME = re.compile(r"[^\s/>]*")
_GAP = re.compile(r"[\s/]*")
# One attribute and the gap before it. A quote opens a value only straight after `=`; when
# that quote never closes, the bare branch takes it and the reader sees the page end there.
_ATTR_STEP = re.compile(r"""[\s/]*(=?[^\s/>=]*)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]*))?""")
_ROOT_NAME = "data-composition-id"
# Elements whose content the browser reads as text up to their own end tag: a `<div` or a
# stray quote inside a script is not markup, so it can neither be the root nor hide it.
_RAW_TEXT = frozenset(
    {"script", "style", "textarea", "title", "xmp", "iframe", "noembed", "noframes", "noscript"}
)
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


Span = tuple[str, int, int, str]
_RAW_CLOSE = {name: re.compile(rf"</{name}[\s/>]", re.IGNORECASE) for name in _RAW_TEXT}


def _end(pattern: re.Pattern[str], text: str, at: int) -> int:
    """Where `pattern`, which also matches the empty string, stops when matched at `at`."""
    m = pattern.match(text, at)
    return m.end() if m is not None else at


def _read_tag(text: str, start: int) -> tuple[str, int, list[Span]] | None:
    """The start tag opening at `start`: its lower-cased name, its end and its attributes as
    (lower-cased name, start, end, unescaped value), offsets relative to `start`, each span
    taking the gap before it. Read as the browser's tokenizer reads it: a quote opens a value
    only after `=`, and a value left open runs to the end of the page (None), so nothing here
    searches the same text twice."""
    name_end = _end(_TAG_NAME, text, start + 1)
    spans: list[Span] = []
    i = name_end
    while (m := _ATTR_STEP.match(text, i)) is not None and m.group(1):
        raw = m.group(2) or ""
        if raw[:1] in ("'", '"') and (len(raw) < 2 or raw[-1] != raw[0]):
            # The quoted branch failed, so this quote never closes: the page ends inside it.
            return None
        # Unquoted, as in `data-width=1920/>`, the slash closes the tag.
        value = raw[1:-1] if raw[:1] in ("'", '"') else raw.rstrip("/")
        spans.append((m.group(1).lower(), i - start, m.end() - start, htmlmod.unescape(value)))
        i = m.end()
    i = _end(_GAP, text, i)
    if i >= len(text):
        return None
    return text[start + 1 : name_end].lower(), i + 1 - start, spans


def _tags(text: str) -> Iterator[tuple[int, int, list[Span]]]:
    """(start, end, attribute spans) of each start tag the browser would build an element
    from, outside templates."""
    for start, end, name, spans in tokens(text):
        if not name.startswith("/"):
            yield start, end, spans


@dataclass(frozen=True)
class Tag:
    """A start or end tag as the browser reads it: `name` lower-cased, `/name` for an end."""

    start: int
    end: int
    name: str
    attrs: dict[str, str]


def tags(text: str) -> Iterator[Tag]:
    """Every start and end tag outside comments, templates and raw text, in page order: what
    a splice into a model-written page walks, so a `</div>` in a value, a comment or a script
    string is never taken for one."""
    for start, end, name, spans in tokens(text):
        yield Tag(start, end, name, _attrs_of(spans))


def tokens(text: str) -> Iterator[tuple[int, int, str, list[Span]]]:
    """(start, end, name, attribute spans) of each tag outside templates, end tags named
    `/name`. Comments, end tags and `<!…>`/`<?…>` are recognized only where
    markup can start, so a `<!--` inside a script or a value hides nothing; raw-text content
    is skipped to its end tag. Foreign content (`<svg><style>`) is read as HTML: close enough
    for finding a root."""
    at, depth = 0, 0
    while (m := _MARKUP.search(text, at)) is not None:
        start, lead = m.start(), m.group(0)
        if lead == "<!--":
            short = next((s for s in ("<!-->", "<!--->") if text.startswith(s, start)), None)
            if short is not None:
                at = start + len(short)
                continue
            closes = [
                i for i in (text.find("-->", start + 4), text.find("--!>", start + 4)) if i >= 0
            ]
            if not closes:
                return
            at = min(closes) + (3 if text.startswith("-->", min(closes)) else 4)
            continue
        if lead in ("<!", "<?") or lead == "</" and not text[start + 2 : start + 3].isalpha():
            shut = text.find(">", start + 2)
            if shut < 0:
                return
            at = shut + 1
            continue
        end_tag = lead == "</"
        read = _read_tag(text, start + 1 if end_tag else start)
        if read is None:
            return
        name, length, spans = read
        at = start + (1 if end_tag else 0) + length
        if end_tag:
            if name == "template" and depth > 0:
                depth -= 1
            elif depth == 0:
                yield start, at, f"/{name}", []
            continue
        if name == "template":
            depth += 1
            continue
        if name == "plaintext":
            return
        if depth == 0:
            yield start, at, name, spans
        if name in _RAW_TEXT:
            shut = _RAW_CLOSE[name].search(text, at)
            if shut is None:
                return
            at = shut.start()


def _spans(tag: str) -> list[Span]:
    read = _read_tag(tag, 0) if tag.startswith("<") else None
    return read[2] if read is not None else []


def attrs(tag: str) -> dict[str, str]:
    """A start tag's attributes, name -> value ('' for a bare one); the first of a repeated
    name wins, as in the browser."""
    return _attrs_of(_spans(tag))


def _attrs_of(spans: list[Span]) -> dict[str, str]:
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
    spans: list[Span] = field(repr=False, compare=False)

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
    for start, end, spans in _tags(page):
        # Read by name, so `data-composition-id-ref` alone is no root.
        if _ROOT_NAME in (found := _attrs_of(spans)):
            return Root(start, end, page[start:end], found, spans)
    return None


def declared_seconds(page: str) -> float | None:
    root = find_root(page)
    return root.seconds() if root is not None else None


def declared_size(page: str) -> tuple[int, int] | None:
    root = find_root(page)
    return root.size() if root is not None else None


def _number(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


_CANONICAL = ("data-composition-id", "data-duration", "data-width", "data-height", "data-finish")


def canonical_root(page: str) -> str:
    """`page` with its root's id, length, size and finish written double-quoted, the rest as
    written. The sidecar reads the length for its timeout and its 900 s cap with a
    double-quote-only pattern, so a page that wrote `data-duration='600'` would get a
    one-minute timeout there; its finish reader is as plain."""
    root = find_root(page)
    if root is None:
        return page
    # Re-quoted only: a value that does not parse ships as written, for check_video to flag,
    # rather than leaving the page with no length or size at all.
    values = {k: root.attrs[k] for k in _CANONICAL if k in root.attrs}
    if (seconds := root.seconds()) is not None:
        values["data-duration"] = _number(seconds)
    # Each cut leaves a space, so neighbors written with no gap (`"5"a=1`) stay apart.
    kept, at = [], 0
    for name, start, end, _ in root.spans:
        if name in _CANONICAL:
            follows = root.tag[end : end + 1]
            kept += [
                root.tag[at:start],
                "" if follows in ("", ">", "/") or follows.isspace() else " ",
            ]
            at = end
    tag = "".join(kept) + root.tag[at:]
    at = _end(_TAG_NAME, tag, 1)
    written = "".join(f' {k}="{htmlmod.escape(v, quote=True)}"' for k, v in values.items())
    return page[: root.start] + tag[:at] + written + tag[at:] + page[root.end :]
