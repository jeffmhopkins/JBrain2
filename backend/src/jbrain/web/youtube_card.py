"""The title and thumbnail for a YouTube link in a chat reply, fetched ON-BOX
(docs/reference/ASSISTANT.md "The chat's YouTube link cards").

A reply that mentions a YouTube video shows a card under the link: thumbnail, title,
channel, tap to play. The PWA asks our own API for the card's data so the phone never
touches YouTube before the owner taps play; this module is what those routes call.

The video id comes from the model's prose, so the egress is bounded by what the id can
say and where it can go, not by its provenance: the id must be YouTube's 11-character
alphabet (`VIDEO_ID`), and it only ever reaches two FIXED Google hosts, YouTube's public
oEmbed endpoint and its thumbnail CDN, never a host the text names. Google sees an id; an
attacker who planted it sees nothing, since an oEmbed or thumbnail request is not a view
and shows up in no uploader's stats. A miss yields None and an outage raises
`YouTubeUnavailable` (never cached); either way the card falls back to a plain "YouTube
video" with the link still working.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx
import structlog

from jbrain.web.fetch import BROWSER_HEADERS, WebFetchError, guard_public_host
from jbrain.web.netguard import pinned_transport

log = structlog.get_logger()

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")

_OEMBED_URL = "https://www.youtube.com/oembed"
_THUMB_URL = "https://i.ytimg.com/vi/{id}/hqdefault.jpg"
_TIMEOUT = 8.0
_MAX_OEMBED_BYTES = 64_000
_MAX_THUMB_BYTES = 150_000
# oEmbed titles are the uploader's free text; the card clamps to two lines anyway.
_MAX_TEXT = 300


class YouTubeUnavailable(Exception):
    """YouTube couldn't be asked just now (the box offline, a timeout, a 5xx, a 429). Unlike
    a miss, it says nothing about the video, so the caller must not remember it."""


@dataclass(frozen=True)
class YouTubeMeta:
    """What the card prints: the video's title and its channel name."""

    title: str
    author: str


def valid_id(video_id: str) -> bool:
    # fullmatch, not `^…$`: Python's `$` also matches before a trailing newline.
    return bool(VIDEO_ID.fullmatch(video_id))


def _transient(status: int) -> bool:
    return status == 429 or status >= 500


def _clean(value: object) -> str:
    return " ".join(str(value).split())[:_MAX_TEXT] if isinstance(value, str) else ""


class YouTubeCardFetcher:
    """Fetch one video's oEmbed metadata or its thumbnail. `transport` is injectable so
    tests run without network; when supplied, the SSRF DNS check is skipped, matching
    `FaviconFetcher`."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=_TIMEOUT,
            transport=pinned_transport(self._transport),
            follow_redirects=False,
        )

    async def meta(self, video_id: str) -> YouTubeMeta | None:
        """The video's title and channel, or None for a bad id, a private, removed or
        not-yet-public video (oEmbed answers those with a 4xx or an untitled body). Raises
        `YouTubeUnavailable` when YouTube couldn't be asked."""
        if not valid_id(video_id):
            return None
        watch = f"https://www.youtube.com/watch?v={video_id}"
        try:
            guard_public_host(_OEMBED_URL, skip_dns=self._transport is not None)
            async with self._client() as client:
                resp = await client.get(
                    _OEMBED_URL, params={"url": watch, "format": "json"}, headers=BROWSER_HEADERS
                )
        except (httpx.HTTPError, httpx.InvalidURL, WebFetchError) as exc:
            log.info("youtube_card.meta_failed", video_id=video_id, error=repr(exc))
            raise YouTubeUnavailable from exc
        if _transient(resp.status_code):
            raise YouTubeUnavailable(f"oembed {resp.status_code}")
        if resp.is_error or len(resp.content) > _MAX_OEMBED_BYTES:
            return None
        try:
            body = resp.json()
        except ValueError:
            return None
        if not isinstance(body, dict):
            return None
        title = _clean(body.get("title"))
        if not title:
            return None
        return YouTubeMeta(title=title, author=_clean(body.get("author_name")))

    async def thumbnail(self, video_id: str) -> bytes | None:
        """The video's 480x360 JPEG thumbnail, or None. Only JPEG bytes are served back:
        anything else (an HTML error page, a placeholder in another format) is refused.
        Raises `YouTubeUnavailable` when YouTube couldn't be asked."""
        if not valid_id(video_id):
            return None
        url = _THUMB_URL.format(id=video_id)
        try:
            guard_public_host(url, skip_dns=self._transport is not None)
            async with self._client() as client:
                resp = await client.get(url, headers=BROWSER_HEADERS)
        except (httpx.HTTPError, httpx.InvalidURL, WebFetchError) as exc:
            log.info("youtube_card.thumb_failed", video_id=video_id, error=repr(exc))
            raise YouTubeUnavailable from exc
        if _transient(resp.status_code):
            raise YouTubeUnavailable(f"thumbnail {resp.status_code}")
        data = resp.content
        if resp.is_error or not data or len(data) > _MAX_THUMB_BYTES:
            return None
        if not data.startswith(b"\xff\xd8\xff"):
            return None
        return data
