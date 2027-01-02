"""The author and text for an X (Twitter) post link in a chat reply, fetched ON-BOX
(docs/reference/ASSISTANT.md "The chat's X post cards").

A reply that links a post on X shows a card under the link: the account and the post's
words, with a tap loading X's own embedded post (its video plays there). The PWA asks our
own API for the card's data, so the phone never touches X before the owner taps; this
module is what that route calls.

The post id comes from the model's prose, so the egress is bounded the same way as the
YouTube card's (`web.youtube_card`): the id must be X's all-digit snowflake before anything
leaves the box, and it only ever reaches one FIXED host, X's public oEmbed endpoint, never
a host the text names. An oEmbed lookup is not a view. X's oEmbed gives no thumbnail, so
the card at rest is text only. A miss yields None and an outage raises `XUnavailable`
(never cached); either way the card falls back to a plain "Post on X" with the link still
working.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
import structlog

from jbrain.web.fetch import BROWSER_HEADERS, WebFetchError, guard_public_host
from jbrain.web.netguard import pinned_transport

log = structlog.get_logger()

# Snowflake ids are 64-bit, so at most 19 digits; the first posts had one or two.
POST_ID = re.compile(r"[1-9][0-9]{0,18}")
HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")

# publish.twitter.com 301s here; asking it directly keeps redirects off.
_OEMBED_URL = "https://publish.x.com/oembed"
_TIMEOUT = 8.0
_MAX_OEMBED_BYTES = 64_000
# A post is at most 280 characters for most accounts; long posts are clamped by the card.
_MAX_TEXT = 600
_MAX_NAME = 100

_X_HOSTS = frozenset(
    {
        "x.com",
        "www.x.com",
        "mobile.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
    }
)
_PARAGRAPH = re.compile(r"<p\b[^>]*>(.*?)</p>", re.DOTALL | re.IGNORECASE)
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
# oEmbed writes an attached photo or video as a trailing pic.twitter.com link in the text.
_MEDIA_LINK = re.compile(r"\bpic\.(?:twitter|x)\.com/\S+")


class XUnavailable(Exception):
    """X couldn't be asked just now (the box offline, a timeout, a 5xx, a 429). Unlike a
    miss, it says nothing about the post, so the caller must not remember it."""


@dataclass(frozen=True)
class XPostMeta:
    """What the card prints: who posted, their handle, the words, and whether the post
    carries a photo or video."""

    author: str
    handle: str
    text: str
    media: bool


def valid_id(post_id: str) -> bool:
    # fullmatch, not `^…$`: Python's `$` also matches before a trailing newline.
    return bool(POST_ID.fullmatch(post_id))


def post_id_of(link: str) -> str | None:
    """The post id in an x.com or twitter.com status link (`/<handle>/status/<id>`,
    `/i/status/<id>`, `/i/web/status/<id>`, a trailing `/video/1` or `/photo/1` too). A
    profile, a search, or any other page names no one post, so it gives None."""
    link = link.strip()
    parsed = urlsplit(link if "//" in link else f"https://{link}")
    if (parsed.hostname or "").lower() not in _X_HOSTS:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if parts[:3] == ["i", "web", "status"]:
        parts = parts[1:]
    found = parts[2] if len(parts) >= 3 and parts[1] in ("status", "statuses") else None
    return found if found and valid_id(found) else None


def _transient(status: int) -> bool:
    # X answers a bot wall or a rate limit with a 403 as often as a 429; neither says the
    # post is gone, so neither may hide the card for the cache's six hours.
    return status in (403, 429) or status >= 500


def _clean(value: object, limit: int) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, str) else ""


def _post_text(markup: str) -> tuple[str, bool]:
    """The post's words from oEmbed's blockquote, and whether it carried media."""
    found = _PARAGRAPH.search(markup)
    if not found:
        return "", False
    text = html.unescape(_TAG.sub("", _BREAK.sub(" ", found.group(1))))
    media = bool(_MEDIA_LINK.search(text))
    return _clean(_MEDIA_LINK.sub("", text), _MAX_TEXT), media


def _handle_of(author_url: object) -> str:
    if not isinstance(author_url, str):
        return ""
    parts = [p for p in urlsplit(author_url).path.split("/") if p]
    return parts[0] if len(parts) == 1 and HANDLE.fullmatch(parts[0]) else ""


class XCardFetcher:
    """Fetch one post's oEmbed metadata. `transport` is injectable so tests run without
    network; when supplied, the SSRF DNS check is skipped, matching `YouTubeCardFetcher`."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport

    async def meta(self, post_id: str) -> XPostMeta | None:
        """The post's author and words, or None for a bad id, a deleted or protected post
        (oEmbed answers those with a 4xx) or a body that names nobody. Raises `XUnavailable`
        when X couldn't be asked."""
        if not valid_id(post_id):
            return None
        # /i/status/ resolves any post without knowing its author's handle.
        target = f"https://x.com/i/status/{post_id}"
        try:
            guard_public_host(_OEMBED_URL, skip_dns=self._transport is not None)
            async with httpx.AsyncClient(
                timeout=_TIMEOUT,
                transport=pinned_transport(self._transport),
                follow_redirects=False,
            ) as client:
                resp = await client.get(
                    _OEMBED_URL,
                    params={"url": target, "omit_script": "true", "dnt": "true"},
                    headers=BROWSER_HEADERS,
                )
        except (httpx.HTTPError, httpx.InvalidURL, WebFetchError) as exc:
            log.info("x_card.meta_failed", post_id=post_id, error=repr(exc))
            raise XUnavailable from exc
        if _transient(resp.status_code):
            raise XUnavailable(f"oembed {resp.status_code}")
        if resp.is_error or len(resp.content) > _MAX_OEMBED_BYTES:
            return None
        try:
            body = resp.json()
        except ValueError:
            return None
        if not isinstance(body, dict):
            return None
        author = _clean(body.get("author_name"), _MAX_NAME)
        handle = _handle_of(body.get("author_url"))
        if not (author or handle):
            return None
        markup = body.get("html")
        text, media = _post_text(markup) if isinstance(markup, str) else ("", False)
        return XPostMeta(author=author or handle, handle=handle, text=text, media=media)
