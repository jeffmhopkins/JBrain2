"""`web_fetch` for Reddit through its official Data API, with the owner's own app key.

Reddit blocks automated readers on its search pages, listings and old.reddit, and its terms
ask scripts to use the API instead. So once the owner has a Reddit "script" app approved and
has pasted its client ID and secret in Settings, a reddit.com URL is answered from
`oauth.reddit.com` rather than the page: a thread with its comment tree, a subreddit listing,
or a search, rendered as plain markdown for `web_fetch` to window like any page.

App-only OAuth (`client_credentials`): read-only public data, and no Reddit password is ever
stored on the box. The token lasts about an hour and is cached until shortly before it lapses.

The hosts are pinned constants and the path is rebuilt from validated parts (a subreddit
name, a base-36 post id, a sort word), never passed through from the model, so no request
can be steered anywhere but Reddit's API. Without a key, or when the API fails, `read`
returns None or raises `RedditUnavailable` and the caller reads the page the ordinary way.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import structlog

log = structlog.get_logger()

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_BASE = "https://oauth.reddit.com"
# Reddit asks for a descriptive User-Agent and throttles generic ones. No username: that would
# put the owner's identity in every request header.
USER_AGENT = "server:jbrain:1.0 (personal read-only research assistant)"

_HOSTS = frozenset(
    {
        "reddit.com",
        "www.reddit.com",
        "old.reddit.com",
        "new.reddit.com",
        "np.reddit.com",
        "m.reddit.com",
        "redd.it",
    }
)
_SUB = re.compile(r"^[A-Za-z0-9_]{2,32}$")
_POST_ID = re.compile(r"^[a-z0-9]{1,12}$")
_SORTS = frozenset({"hot", "new", "top", "rising", "controversial"})
_SEARCH_SORTS = frozenset({"relevance", "hot", "top", "new", "comments"})
_TIMES = frozenset({"hour", "day", "week", "month", "year", "all"})

_TIMEOUT = httpx.Timeout(20.0)
# Renew this long before the token's stated expiry, so a request never carries a lapsing one.
_TOKEN_SLACK_S = 120.0
_LISTING_LIMIT = 25
_COMMENT_LIMIT = 200
_COMMENT_DEPTH = 8
_SELFTEXT_PREVIEW = 400
# A thread's rendered text stops growing here; web_fetch windows within it.
_MAX_RENDER_CHARS = 400_000

Credentials = Callable[[], Awaitable[tuple[str, str]]]


class RedditUnavailable(Exception):
    """The API could not answer (a rejected key, a rate limit, Reddit down). The caller falls
    back to the ordinary page fetch, with this message as a note."""


@dataclass(frozen=True)
class RedditPage:
    url: str
    title: str
    text: str


@dataclass(frozen=True)
class _Target:
    kind: str  # "thread" | "listing" | "search"
    path: str
    params: tuple[tuple[str, str], ...]
    label: str


def _first(query: dict[str, list[str]], key: str) -> str:
    values = query.get(key) or [""]
    return values[0].strip()


def parse_target(url: str) -> _Target | None:
    """The API request a Reddit URL maps to, or None for a page the API reader doesn't cover
    (a user page, a wiki page, a share link), which then reads the ordinary way."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in _HOSTS:
        return None
    segs = [s for s in parts.path.split("/") if s]
    query = parse_qs(parts.query)
    if host == "redd.it":
        if len(segs) == 1 and _POST_ID.match(segs[0].lower()):
            return _thread(segs[0].lower())
        return None
    if len(segs) >= 2 and segs[0] == "comments" and _POST_ID.match(segs[1].lower()):
        return _thread(segs[1].lower())
    if segs and segs[0] == "search":
        return _search(None, query)
    if len(segs) < 2 or segs[0] != "r" or not _SUB.match(segs[1]):
        return None
    sub = segs[1]
    rest = segs[2:]
    if len(rest) >= 2 and rest[0] == "comments" and _POST_ID.match(rest[1].lower()):
        return _thread(rest[1].lower())
    if rest and rest[0] == "search":
        return _search(sub, query)
    sort = rest[0].lower() if rest else "hot"
    if len(rest) > 1 or sort not in _SORTS:
        return None
    params: list[tuple[str, str]] = [("limit", str(_LISTING_LIMIT))]
    window = _first(query, "t").lower()
    if sort in {"top", "controversial"} and window in _TIMES:
        params.append(("t", window))
    return _Target("listing", f"/r/{sub}/{sort}", tuple(params), f"r/{sub} · {sort}")


def _thread(post_id: str) -> _Target:
    params = (("limit", str(_COMMENT_LIMIT)), ("depth", str(_COMMENT_DEPTH)), ("sort", "top"))
    return _Target("thread", f"/comments/{post_id}", params, post_id)


def _search(sub: str | None, query: dict[str, list[str]]) -> _Target | None:
    q = _first(query, "q")
    if not q:
        return None
    params: list[tuple[str, str]] = [("q", q[:512]), ("limit", str(_LISTING_LIMIT))]
    sort = _first(query, "sort").lower()
    if sort in _SEARCH_SORTS:
        params.append(("sort", sort))
    window = _first(query, "t").lower()
    if window in _TIMES:
        params.append(("t", window))
    if sub is not None:
        # A subreddit's own search page searches only that subreddit unless it says otherwise.
        restrict = _first(query, "restrict_sr").lower()
        params.append(("restrict_sr", "0" if restrict in {"0", "false", "off"} else "1"))
        return _Target("search", f"/r/{sub}/search", tuple(params), f"r/{sub} search: {q}")
    return _Target("search", "/search", tuple(params), f"Reddit search: {q}")


def _when(created: object) -> str:
    if isinstance(created, (int, float)) and not isinstance(created, bool):
        return datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%d %H:%M UTC")
    return ""


def _post_meta(post: dict) -> str:
    bits = [
        f"r/{post.get('subreddit', '')}",
        f"u/{post.get('author', '[deleted]')}",
        f"{post.get('score', 0)} points",
        f"{post.get('num_comments', 0)} comments",
        _when(post.get("created_utc")),
    ]
    return " · ".join(b for b in bits if b)


def _render_listing(label: str, data: object) -> str:
    children = data.get("data", {}).get("children", []) if isinstance(data, dict) else []
    lines = [f"# {label}", ""]
    posts = [c.get("data", {}) for c in children if isinstance(c, dict) and c.get("kind") == "t3"]
    if not posts:
        lines.append("No posts found.")
    for n, post in enumerate(posts, 1):
        lines.append(f"{n}. {post.get('title', '').strip()}")
        lines.append(f"   {_post_meta(post)}")
        lines.append(f"   https://www.reddit.com{post.get('permalink', '')}")
        if not post.get("is_self") and post.get("url"):
            lines.append(f"   Link: {post['url']}")
        body = str(post.get("selftext") or "").strip().replace("\n", " ")
        if body:
            more = "…" if len(body) > _SELFTEXT_PREVIEW else ""
            lines.append(f"   {body[:_SELFTEXT_PREVIEW]}{more}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_comments(children: list, depth: int, out: list[str], budget: list[int]) -> None:
    pad = "  " * depth
    for child in children:
        if budget[0] <= 0 or not isinstance(child, dict):
            return
        data = child.get("data", {})
        if child.get("kind") == "more":
            count = data.get("count", 0)
            if count:
                out.append(f"{pad}- ({count} more replies not loaded)")
            continue
        if child.get("kind") != "t1":
            continue
        body = str(data.get("body") or "").strip().replace("\n", f"\n{pad}  ")
        line = f"{pad}- u/{data.get('author', '[deleted]')} ({data.get('score', 0)} points): {body}"
        out.append(line)
        budget[0] -= len(line)
        replies = data.get("replies")
        if isinstance(replies, dict):
            _render_comments(replies.get("data", {}).get("children", []), depth + 1, out, budget)


def _render_thread(data: object) -> tuple[str, str]:
    if not (isinstance(data, list) and len(data) == 2):
        raise RedditUnavailable("Reddit returned an unexpected thread shape")
    posts = data[0].get("data", {}).get("children", []) if isinstance(data[0], dict) else []
    if not posts:
        raise RedditUnavailable("Reddit returned no post for that thread")
    post = posts[0].get("data", {})
    title = str(post.get("title", "")).strip()
    lines = [f"# {title}", "", _post_meta(post)]
    if not post.get("is_self") and post.get("url"):
        lines.append(f"Link: {post['url']}")
    body = str(post.get("selftext") or "").strip()
    if body:
        lines += ["", body]
    lines += ["", "## Comments", ""]
    comments = data[1].get("data", {}).get("children", []) if isinstance(data[1], dict) else []
    rendered: list[str] = []
    _render_comments(comments, 0, rendered, [_MAX_RENDER_CHARS])
    lines += rendered or ["No comments."]
    return title, "\n".join(lines) + "\n"


class RedditReader:
    """Answers reddit.com URLs from the official API when the owner's app key is set."""

    def __init__(
        self,
        credentials: Credentials,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._credentials = credentials
        self._transport = transport
        self._clock = clock
        # (client_id, secret, token, renew_at): keyed on both halves, so a rotated secret is
        # proven by the next request instead of riding the old token for up to an hour.
        self._token: tuple[str, str, str, float] | None = None
        self._lock = asyncio.Lock()

    @staticmethod
    def handles(url: str) -> bool:
        return parse_target(url) is not None

    async def configured(self) -> bool:
        client_id, secret = await self._credentials()
        return bool(client_id and secret)

    async def read(self, url: str) -> RedditPage | None:
        """The page for `url` from the API, or None when no key is set or the URL isn't one the
        reader covers. Raises RedditUnavailable when the API itself can't answer."""
        target = parse_target(url)
        if target is None:
            return None
        client_id, secret = await self._credentials()
        if not (client_id and secret):
            return None
        data = await self._get(client_id, secret, target)
        if target.kind == "thread":
            title, text = _render_thread(data)
            return RedditPage(url=url, title=title, text=text)
        return RedditPage(url=url, title=target.label, text=_render_listing(target.label, data))

    async def probe(self) -> tuple[bool, str]:
        """The Settings "Test" button: get a token and read one post, saying what failed."""
        client_id, secret = await self._credentials()
        if not (client_id and secret):
            return False, "No Reddit client ID and secret are set."
        target = _Target("listing", "/r/popular/hot", (("limit", "1"),), "r/popular")
        try:
            await self._get(client_id, secret, target)
        except RedditUnavailable as exc:
            return False, str(exc)
        return True, "Reddit accepted the key and returned a post."

    async def _get(self, client_id: str, secret: str, target: _Target) -> object:
        for attempt in range(2):
            token = await self._access_token(client_id, secret, renew=attempt > 0)
            try:
                async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as c:
                    resp = await c.get(
                        f"{API_BASE}{target.path}",
                        params=[*target.params, ("raw_json", "1")],
                        headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
                    )
            except httpx.HTTPError as exc:
                log.warning("reddit.api_failed", error=repr(exc))
                raise RedditUnavailable("Reddit's API could not be reached") from exc
            if resp.status_code == 401 and attempt == 0:
                continue  # the cached token lapsed early or was revoked: renew once
            if resp.status_code == 429:
                raise RedditUnavailable("Reddit's API rate limit was hit; try again in a minute")
            if resp.status_code in {403, 404}:
                raise RedditUnavailable(
                    f"Reddit's API refused that page (HTTP {resp.status_code}); it may be"
                    " private, quarantined or removed"
                )
            if resp.is_error:
                raise RedditUnavailable(f"Reddit's API answered HTTP {resp.status_code}")
            try:
                return resp.json()
            except ValueError as exc:
                raise RedditUnavailable("Reddit's API returned something that isn't JSON") from exc
        raise RedditUnavailable("Reddit rejected the app's token")

    async def _access_token(self, client_id: str, secret: str, *, renew: bool) -> str:
        async with self._lock:
            held = self._token
            fresh = held and held[:2] == (client_id, secret) and self._clock() < held[3]
            if not renew and held and fresh:
                return held[2]
            try:
                async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as c:
                    resp = await c.post(
                        TOKEN_URL,
                        data={"grant_type": "client_credentials"},
                        auth=(client_id, secret),
                        headers={"User-Agent": USER_AGENT},
                    )
            except httpx.HTTPError as exc:
                log.warning("reddit.token_failed", error=repr(exc))
                raise RedditUnavailable("Reddit's sign-in could not be reached") from exc
            if resp.status_code in {400, 401, 403}:
                self._token = None
                raise RedditUnavailable(
                    "Reddit rejected the client ID and secret (check them, and that the app"
                    " is approved)"
                )
            if resp.is_error:
                raise RedditUnavailable(f"Reddit's sign-in answered HTTP {resp.status_code}")
            try:
                body = resp.json()
            except ValueError as exc:
                raise RedditUnavailable("Reddit's sign-in returned something unexpected") from exc
            token = body.get("access_token") if isinstance(body, dict) else None
            if not isinstance(token, str) or not token:
                raise RedditUnavailable("Reddit's sign-in returned no token")
            ttl = body.get("expires_in", 3600)
            ttl = (
                float(ttl)
                if isinstance(ttl, (int, float)) and not isinstance(ttl, bool)
                else 3600.0
            )
            renew_at = self._clock() + max(ttl - _TOKEN_SLACK_S, 60.0)
            self._token = (client_id, secret, token, renew_at)
            return token
