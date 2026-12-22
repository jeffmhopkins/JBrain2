"""A dependency-free HTML → markdown pass, shared by the jerv web fetch and the
archivist's email triage.

Drops non-content/boilerplate subtrees (scripts, styles, nav/header/footer/aside),
renders headings, lists, emphasis, inline links, and fenced code as markdown, and
collapses incidental whitespace outside code. It is a pragmatic streaming heuristic
over `html.parser`, not a full DOM/readability engine — but it turns a wall of HTML
(an email's body, a fetched page) into the compact, readable text an LLM reasons over
far better than raw markup, with no third-party dependency.

`extract_page` additionally returns the title and the page's outbound links (for the
web fetcher's navigation); `html_to_markdown` is the body-only shortcut email triage
uses.
"""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlparse

# Tags whose entire subtree is dropped: non-content (script/style/svg/…) plus the
# page-boilerplate landmarks (nav/header/footer/aside) a readability pass would strip.
_DROP_TAGS = frozenset(
    {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside"}
)
# Tags that just force a line break in the prose stream (their own markup carries no
# markdown). Headings, list items, emphasis, links, and code are handled explicitly.
_BLOCK_TAGS = frozenset({"p", "div", "tr", "section", "article"})
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
# Inline emphasis → markdown markers (the same token opens and closes).
_EMPHASIS = {"strong": "**", "b": "**", "em": "*", "i": "*"}


def _normalize_prose(raw: str) -> str:
    """Collapse a prose run's incidental HTML whitespace into tidy lines, keeping at
    most one blank line between paragraphs (markdown ignores the rest)."""
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def _format_code(raw: str) -> str:
    """A `<pre>` block as a fenced markdown code block, indentation preserved (only
    trailing whitespace and surrounding blank lines trimmed) — the one place we do
    NOT collapse whitespace, since it carries the code's meaning."""
    code = "\n".join(line.rstrip() for line in raw.strip("\n").splitlines())
    return f"```\n{code}\n```" if code.strip() else ""


class _Extractor(HTMLParser):
    """Drop non-content/boilerplate subtrees, render headings/lists/emphasis/links/code
    as markdown, and gather the page's links (resolved to absolute http(s) URLs against
    `base`). Not a full DOM/readability engine — a pragmatic streaming heuristic."""

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base = base
        self._out: list[str] = []  # finished blocks (prose + fenced code), in order
        self._buf: list[str] = []  # the prose run being built, pre-normalization
        self._code: list[str] = []  # raw text inside the current <pre>
        self._skip_depth = 0  # >0 inside a dropped/boilerplate subtree
        self._pre_depth = 0  # >0 inside a <pre> (verbatim, no markup)
        self._in_title = False
        self.title = ""
        self.hrefs: list[str] = []
        self._link_href: str | None = None  # set while inside an <a>; its text buffers
        self._link_buf: list[str] = []

    def _flush_prose(self) -> None:
        if text := _normalize_prose("".join(self._buf)):
            self._out.append(text)
        self._buf = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
            return
        if tag == "pre":
            self._flush_prose()
            self._pre_depth += 1
            return
        if self._pre_depth or self._link_href is not None:
            # Inside <pre> (verbatim) or an <a> (text-only): ignore nested markup.
            return
        if tag == "a":
            href = next((v for n, v in attrs if n == "href" and v), None)
            if href:
                self._link_href = href
                self._link_buf = []
            return
        if tag in _HEADINGS:
            self._buf.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self._buf.append("\n- ")
        elif tag == "code":
            self._buf.append("`")
        elif tag in _EMPHASIS:
            self._buf.append(_EMPHASIS[tag])
        elif tag == "br" or tag in _BLOCK_TAGS:
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
            return
        if tag == "pre":
            if self._pre_depth:
                self._pre_depth -= 1
                if self._pre_depth == 0:
                    if block := _format_code("".join(self._code)):
                        self._out.append(block)
                    self._code = []
            return
        if self._pre_depth:
            return
        if tag == "a" and self._link_href is not None:
            self._close_link()
            return
        if self._link_href is not None:
            return
        if tag == "code" or tag in _EMPHASIS:
            self._buf.append(_EMPHASIS.get(tag, "`"))
        elif tag in _HEADINGS or tag in _BLOCK_TAGS:
            self._buf.append("\n")

    def _close_link(self) -> None:
        """Emit the just-closed anchor as a markdown link, resolving its href to an
        absolute http(s) URL (and recording it for the navigable link list). A
        non-http(s) target (mailto:, javascript:) keeps only its text."""
        text = " ".join("".join(self._link_buf).split())
        absolute = urldefrag(urljoin(self._base, (self._link_href or "").strip()))[0]
        self._link_href = None
        self._link_buf = []
        if urlparse(absolute).scheme in ("http", "https"):
            self.hrefs.append(absolute)
            self._buf.append(f"[{text}]({absolute})" if text else absolute)
        elif text:
            self._buf.append(text)

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data
            return
        if self._pre_depth:
            self._code.append(data)
            return
        if self._link_href is not None:
            self._link_buf.append(data)
            return
        self._buf.append(data)

    def markdown(self) -> str:
        self._flush_prose()
        body = "\n\n".join(block for block in self._out if block)
        while "\n\n\n" in body:
            body = body.replace("\n\n\n", "\n\n")
        return body.strip()


def extract_page(html: str, *, base: str) -> tuple[str, str, list[str]]:
    """(title, markdown, hrefs) for a full HTML page — the web fetcher's view, where
    `base` resolves relative links to absolute http(s) URLs for navigation."""
    parser = _Extractor(base)
    parser.feed(html)
    return parser.title.strip(), parser.markdown(), parser.hrefs


def html_to_markdown(html: str, *, base: str = "") -> str:
    """Just the markdown body of an HTML fragment (no title/links) — what email triage
    feeds the classifier. `base` is usually irrelevant for email (links are absolute);
    a relative href with no base simply keeps its text."""
    parser = _Extractor(base)
    parser.feed(html)
    return parser.markdown()


# File links worth listing beside a page's pictures: what `save_file` can keep. Matched on
# the URL path's extension, since a link says nothing else about what it serves.
_MEDIA_EXTENSIONS = (
    ".pdf",
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".flac",
    ".mp4",
    ".mov",
    ".webm",
    ".mkv",
    ".csv",
    ".json",
    ".txt",
    ".md",
)
_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
# Below this a declared width or height is an icon, a spacer or a tracking pixel.
_MIN_PICTURE_SIDE = 48
_MAX_MEDIA_URL = 2048


def _largest_srcset(srcset: str) -> str:
    """The widest candidate of a `srcset` ("a.jpg 320w, b.jpg 1280w"): the thumbnail in
    `src` is often a fraction of the picture the page links."""
    best, best_w = "", -1.0
    for part in srcset.split(","):
        bits = part.split()
        if not bits:
            continue
        size = bits[1] if len(bits) > 1 else "1x"
        try:
            w = float(size[:-1]) if size[-1] in "wx" else 0.0
        except ValueError:
            w = 0.0
        if w > best_w:
            best, best_w = bits[0], w
    return best


class _MediaCollector(HTMLParser):
    """A page's pictures (img, picture source, og:image) and its links to media files,
    each with the alt text or link text that says what it is."""

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base = base
        self.items: list[tuple[str, str, str]] = []  # (kind, url, label)
        self._link: str | None = None
        self._link_text: list[str] = []

    def _add(self, kind: str, raw: str, label: str) -> None:
        url = urldefrag(urljoin(self._base, raw.strip()))[0]
        # A URL goes into the tool result unframed, so one carrying spaces or running long
        # is a hostile page writing prose there, not an address: dropped.
        if len(url) > _MAX_MEDIA_URL or any(c.isspace() or ord(c) < 32 for c in url):
            return
        if urlparse(url).scheme in ("http", "https"):
            self.items.append((kind, url, " ".join(label.split())))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {n: v or "" for n, v in attrs}
        if tag == "img":
            for side in ("width", "height"):
                if a.get(side, "").isdigit() and int(a[side]) < _MIN_PICTURE_SIDE:
                    return
            src = _largest_srcset(a.get("srcset", "")) or a.get("data-src") or a.get("src", "")
            if src and not src.startswith("data:"):
                self._add("image", src, a.get("alt", "") or a.get("title", ""))
        elif tag == "source" and a.get("srcset"):
            self._add("image", _largest_srcset(a["srcset"]), "")
        elif tag in ("source", "video", "audio") and a.get("src"):
            self._add("file", a["src"], a.get("title", ""))
        elif tag == "meta" and (a.get("property") or a.get("name")) in (
            "og:image",
            "twitter:image",
        ):
            if a.get("content"):
                self._add("image", a["content"], "the page's preview picture")
        elif tag == "a" and a.get("href"):
            self._link = a["href"]
            self._link_text = []

    def handle_data(self, data: str) -> None:
        if self._link is not None:
            self._link_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or self._link is None:
            return
        href, self._link = self._link, None
        path = urlparse(urljoin(self._base, href)).path.lower()
        if path.endswith(_IMAGE_EXTENSIONS):
            self._add("image", href, "".join(self._link_text))
        elif path.endswith(_MEDIA_EXTENSIONS):
            self._add("file", href, "".join(self._link_text))


def page_media(html: str, *, base: str, limit: int) -> list[tuple[str, str, str]]:
    """(kind, absolute url, label) for each picture and media file a page shows or links,
    `kind` "image" or "file", in page order, each URL once, at most `limit`. A picture the
    page linked is often bigger than the one it showed, so both are kept."""
    parser = _MediaCollector(base)
    parser.feed(html)
    seen: set[str] = set()
    out: list[tuple[str, str, str]] = []
    for kind, url, label in parser.items:
        if url in seen or urlparse(url).path.lower().endswith(".svg"):
            continue
        seen.add(url)
        out.append((kind, url, label))
        if len(out) >= limit:
            break
    return out


# The tags a page names its share picture with, best first: a share card reads `og:image`
# before the rest, and `secure_url` is the same picture over https.
_PREVIEW_KEYS = (
    "og:image:secure_url",
    "og:image",
    "og:image:url",
    "twitter:image",
    "twitter:image:src",
    "image_src",
)


class _PreviewCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {n: (v or "").strip() for n, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            value = a.get("content", "")
        elif tag == "link" and "image_src" in a.get("rel", "").lower().split():
            key, value = "image_src", a.get("href", "")
        else:
            return
        if key in _PREVIEW_KEYS and value:
            self.found.setdefault(key, value)


def preview_picture(html: str, *, base: str) -> str | None:
    """The absolute http(s) address of the picture a page offers for link previews (its
    `og:image`, `twitter:image` or `image_src`), else None. The address a chat app shows
    when the page is shared, so it is the page's own public picture of itself."""
    parser = _PreviewCollector()
    parser.feed(html)
    for key in _PREVIEW_KEYS:
        raw = parser.found.get(key)
        if not raw:
            continue
        url = urldefrag(urljoin(base, raw))[0]
        if len(url) > _MAX_MEDIA_URL or any(c.isspace() or ord(c) < 32 for c in url):
            continue
        if urlparse(url).scheme in ("http", "https"):
            return url
    return None
