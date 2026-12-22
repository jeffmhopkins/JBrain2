"""Where a picture on a social site really lives, for the tools that pull images.

Seen live 2026-12-22: asked for a photo of a Starship catch, jerv found two Instagram posts
through image search, and both picture addresses were `lookaside.instagram.com` crawler
links. Those answer only Instagram's partner crawlers; anyone else gets a web page, so
fetch_image refused both. A post's public picture has its own address that needs no
sign-in: `instagram.com/p/<code>/media/?size=l` redirects to the full-size file on the
CDN. A crawler link names the post by its numeric media id, and the post's `<code>` is
that same number written in Instagram's base-64 alphabet, so it converts with arithmetic.

Facebook's `lookaside.fbsbx.com` links have no such public address, so they are left as
they are and fail honestly: the tool then tells jerv to take a picture from another site.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_INSTAGRAM_HOSTS = ("instagram.com", "www.instagram.com", "m.instagram.com")
_POST_PATH = re.compile(r"^/(?:[A-Za-z0-9._]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]{5,40})/?")
_MEDIA_ID = re.compile(r"^(\d{6,25})(?:_\d+)?$")


def _shortcode(media_id: int) -> str:
    code = ""
    while media_id:
        media_id, digit = divmod(media_id, 64)
        code = _ALPHABET[digit] + code
    return code


def _media_url(code: str) -> str:
    return f"https://www.instagram.com/p/{code}/media/?size=l"


def picture_address(url: str) -> str:
    """The address to fetch for `url`'s picture: an Instagram post or crawler link becomes
    the post's public full-size picture; any other address comes back unchanged."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url
    host = (parts.hostname or "").lower()
    if host in _INSTAGRAM_HOSTS:
        if parts.path.rstrip("/").endswith("/media"):
            return url
        match = _POST_PATH.match(parts.path)
        return _media_url(match.group(1)) if match else url
    if host == "lookaside.instagram.com":
        raw = (parse_qs(parts.query).get("media_id") or [""])[0]
        match = _MEDIA_ID.match(raw)
        return _media_url(_shortcode(int(match.group(1)))) if match else url
    return url
