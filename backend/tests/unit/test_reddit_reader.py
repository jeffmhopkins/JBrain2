"""jbrain.web.reddit: Reddit URLs read through the official API with the owner's app key.
Reddit's HTTP is faked; the routes and rendering are checked against its real JSON shapes."""

import httpx
import pytest

from jbrain.agent.loop import ToolContext
from jbrain.agent.webtools import build_web_handlers
from jbrain.db.session import SessionContext
from jbrain.web.fetch import WebFetcher
from jbrain.web.reddit import RedditReader, RedditUnavailable, parse_target
from jbrain.web.search import SearxngClient


def _post(**kw: object) -> dict:
    data = {
        "title": "An aircraft flew into the TFR at Vandenberg",
        "subreddit": "flightradar24",
        "author": "spotter",
        "score": 412,
        "num_comments": 2,
        "created_utc": 1766534400,
        "permalink": "/r/flightradar24/comments/1ys765f/an_aircraft/",
        "is_self": True,
        "selftext": "N2164G, a PA-28.",
        "url": "https://www.reddit.com/r/flightradar24/comments/1ys765f/an_aircraft/",
    }
    data.update(kw)
    return {"kind": "t3", "data": data}


_THREAD = [
    {"data": {"children": [_post()]}},
    {
        "data": {
            "children": [
                {
                    "kind": "t1",
                    "data": {
                        "author": "atc_nerd",
                        "score": 90,
                        "body": "Owned by Aulton New Energy.\nMonterey based.",
                        "replies": {
                            "data": {
                                "children": [
                                    {
                                        "kind": "t1",
                                        "data": {"author": "op", "score": 5, "body": "Thanks!"},
                                    },
                                    {"kind": "more", "data": {"count": 7}},
                                ]
                            }
                        },
                    },
                },
                {"kind": "t1", "data": {"author": "b", "score": 1, "body": "Wild.", "replies": ""}},
            ]
        }
    },
]
_LISTING = {
    "data": {
        "children": [
            _post(),
            _post(title="Link post", is_self=False, url="https://example.com/x", selftext=""),
        ]
    }
}


class _Reddit:
    """A fake Reddit: the token endpoint and oauth.reddit.com, recording what was asked."""

    def __init__(self, *, api_status: int = 200, token_status: int = 200) -> None:
        self.requests: list[httpx.Request] = []
        self.api_status = api_status
        self.token_status = token_status
        self.tokens = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "www.reddit.com" and request.url.path == "/api/v1/access_token":
            self.tokens += 1
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "nope"})
            return httpx.Response(200, json={"access_token": f"t{self.tokens}", "expires_in": 3600})
        assert request.url.host == "oauth.reddit.com"
        if self.api_status != 200:
            return httpx.Response(self.api_status)
        if request.url.path.startswith("/comments/"):
            return httpx.Response(200, json=_THREAD)
        return httpx.Response(200, json=_LISTING)

    @property
    def api_calls(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "oauth.reddit.com"]


def _reader(
    fake: _Reddit, creds: tuple[str, str] = ("id", "secret"), clock: list[float] | None = None
) -> RedditReader:
    async def credentials() -> tuple[str, str]:
        return creds

    now = clock if clock is not None else [0.0]
    return RedditReader(credentials, transport=httpx.MockTransport(fake), clock=lambda: now[0])


@pytest.mark.parametrize(
    ("url", "path", "params"),
    [
        (
            "https://www.reddit.com/r/flightradar24/comments/1ys765f/an_aircraft/",
            "/comments/1ys765f",
            {"sort": "top"},
        ),
        ("https://old.reddit.com/comments/1ys765f", "/comments/1ys765f", {}),
        ("https://redd.it/1ys765f", "/comments/1ys765f", {}),
        ("https://www.reddit.com/r/flightradar24/", "/r/flightradar24/hot", {"limit": "25"}),
        ("https://reddit.com/r/flightradar24/new/", "/r/flightradar24/new", {}),
        ("https://www.reddit.com/r/x_y/top/?t=week", "/r/x_y/top", {"t": "week"}),
        (
            "https://www.reddit.com/r/flightradar24/search/?q=vandenberg&sort=new&t=month",
            "/r/flightradar24/search",
            {"q": "vandenberg", "sort": "new", "t": "month", "restrict_sr": "1"},
        ),
        ("https://old.reddit.com/search?q=tfr+scrub", "/search", {"q": "tfr scrub"}),
    ],
)
def test_urls_map_to_api_requests(url: str, path: str, params: dict[str, str]) -> None:
    target = parse_target(url)
    assert target is not None and target.path == path
    assert params.items() <= dict(target.params).items()


@pytest.mark.parametrize(
    "url",
    [
        "https://www.reddit.com/user/someone/",
        "https://www.reddit.com/r/x/wiki/index",
        "https://www.reddit.com/r/x/s/AbCdEf",
        "https://www.reddit.com/r/x/search?q=",
        "https://www.reddit.com/r/../comments/abc",
        "https://www.reddit.com/r/x/comments/NOT-AN-ID",
        "https://evilreddit.com/r/x/",
        "https://redd.it/",
        "not a url",
    ],
)
def test_pages_the_api_reader_does_not_cover_fall_through(url: str) -> None:
    assert parse_target(url) is None and not RedditReader.handles(url)


async def test_a_thread_renders_post_and_comment_tree() -> None:
    fake = _Reddit()
    page = await _reader(fake).read("https://www.reddit.com/r/flightradar24/comments/1ys765f/x/")
    assert page is not None and page.title.startswith("An aircraft")
    assert "N2164G, a PA-28." in page.text
    assert "- u/atc_nerd (90 points): Owned by Aulton New Energy.\n  Monterey based." in page.text
    assert "  - u/op (5 points): Thanks!" in page.text
    assert "(7 more replies not loaded)" in page.text
    assert "2025-12-24" in page.text
    [call] = fake.api_calls
    assert call.headers["authorization"] == "Bearer t1"
    assert "jbrain" in call.headers["user-agent"]
    assert call.url.params["raw_json"] == "1"


async def test_a_listing_renders_each_post_with_its_link() -> None:
    page = await _reader(_Reddit()).read("https://www.reddit.com/r/flightradar24/search/?q=tfr")
    assert page is not None and page.title == "r/flightradar24 search: tfr"
    assert "1. An aircraft flew into the TFR" in page.text
    assert "https://www.reddit.com/r/flightradar24/comments/1ys765f/an_aircraft/" in page.text
    assert "Link: https://example.com/x" in page.text


async def test_an_empty_listing_says_so() -> None:
    fake = _Reddit()
    reader = _reader(fake)

    def empty(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth.reddit.com":
            return httpx.Response(200, json={"data": {"children": []}})
        return fake(request)

    reader = RedditReader(reader._credentials, transport=httpx.MockTransport(empty))
    page = await reader.read("https://www.reddit.com/r/flightradar24/")
    assert page is not None and "No posts found." in page.text


async def test_no_key_means_no_api_call() -> None:
    fake = _Reddit()
    assert await _reader(fake, creds=("id", "")).read("https://redd.it/abc") is None
    assert fake.requests == []


async def test_the_token_is_cached_then_renewed_before_it_lapses() -> None:
    fake = _Reddit()
    clock = [0.0]
    reader = _reader(fake, clock=clock)
    await reader.read("https://redd.it/abc")
    await reader.read("https://redd.it/abc")
    assert fake.tokens == 1
    clock[0] = 3600.0  # past expiry less the renewal slack
    await reader.read("https://redd.it/abc")
    assert fake.tokens == 2


async def test_a_401_renews_the_token_once() -> None:
    fake = _Reddit()
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth.reddit.com":
            seen.append(request.headers["authorization"])
            if len(seen) == 1:
                return httpx.Response(401)
        return fake(request)

    reader = RedditReader(_reader(fake)._credentials, transport=httpx.MockTransport(handle))
    assert await reader.read("https://redd.it/abc") is not None
    assert seen == ["Bearer t1", "Bearer t2"]


@pytest.mark.parametrize(
    ("api_status", "token_status", "words"),
    [
        (200, 401, "rejected the client ID"),
        (200, 500, "HTTP 500"),
        (429, 200, "rate limit"),
        (403, 200, "private"),
        (503, 200, "HTTP 503"),
    ],
)
async def test_api_failures_say_what_happened(
    api_status: int, token_status: int, words: str
) -> None:
    reader = _reader(_Reddit(api_status=api_status, token_status=token_status))
    with pytest.raises(RedditUnavailable) as excinfo:
        await reader.read("https://www.reddit.com/r/flightradar24/new/")
    assert words in str(excinfo.value)
    ok, detail = await reader.probe()
    assert not ok and words in detail


async def test_probe_reports_a_working_key() -> None:
    assert await _reader(_Reddit()).probe() == (
        True,
        "Reddit accepted the key and returned a post.",
    )


async def test_an_unreachable_api_is_unavailable() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    async def creds() -> tuple[str, str]:
        return "id", "secret"

    reader = RedditReader(creds, transport=httpx.MockTransport(down))
    with pytest.raises(RedditUnavailable, match="could not be reached"):
        await reader.read("https://redd.it/abc")


# --- Through web_fetch ------------------------------------------------------------------


def _ctx() -> ToolContext:
    ctx = ToolContext(
        session=SessionContext(principal_kind="owner"),
        scopes=(),
        agent_tools=frozenset({"web_fetch"}),
    )
    return ctx


def _web_fetch(reader: RedditReader | None, page_hits: list[str]):  # type: ignore[no-untyped-def]
    def page(request: httpx.Request) -> httpx.Response:
        page_hits.append(str(request.url))
        body = b"<html><body><p>" + b"The page read the ordinary way. " * 20 + b"</p></body></html>"
        return httpx.Response(200, content=body, headers={"content-type": "text/html"})

    fetcher = WebFetcher(transport=httpx.MockTransport(page))
    return build_web_handlers(SearxngClient(""), fetcher, reddit=reader)["web_fetch"]


async def test_web_fetch_answers_reddit_from_the_api() -> None:
    hits: list[str] = []
    fetch = _web_fetch(_reader(_Reddit()), hits)
    out = str(await fetch({"url": "https://www.reddit.com/r/flightradar24/search/?q=tfr"}, _ctx()))
    assert "1. An aircraft flew into the TFR" in out
    assert hits == []  # the page itself was never fetched


async def test_web_fetch_finds_within_a_thread() -> None:
    fetch = _web_fetch(_reader(_Reddit()), [])
    out = str(await fetch({"url": "https://redd.it/1ys765f", "find": "Aulton"}, _ctx()))
    assert "Aulton New Energy" in out


async def test_web_fetch_falls_back_to_the_page_with_a_note() -> None:
    hits: list[str] = []
    fetch = _web_fetch(_reader(_Reddit(api_status=503)), hits)
    out = str(await fetch({"url": "https://www.reddit.com/r/flightradar24/new/"}, _ctx()))
    assert "read the ordinary way" in out and "Reddit API unavailable" in out
    assert hits == ["https://www.reddit.com/r/flightradar24/new/"]


async def test_web_fetch_without_a_key_reads_the_page() -> None:
    hits: list[str] = []
    fetch = _web_fetch(_reader(_Reddit(), creds=("", "")), hits)
    out = str(await fetch({"url": "https://www.reddit.com/r/flightradar24/new/"}, _ctx()))
    assert "Reddit API" not in out and hits


async def test_a_rotated_secret_gets_a_new_token() -> None:
    fake = _Reddit()
    creds = ["id", "old"]

    async def credentials() -> tuple[str, str]:
        return creds[0], creds[1]

    reader = RedditReader(credentials, transport=httpx.MockTransport(fake), clock=lambda: 0.0)
    await reader.read("https://redd.it/abc")
    creds[1] = "new"
    await reader.read("https://redd.it/abc")
    assert fake.tokens == 2


class _Skips:
    def __init__(self, hosts: set[str]) -> None:
        self.hosts = hosts
        self.recorded: list[str] = []

    async def active_hosts(self) -> set[str]:
        return self.hosts

    async def record(self, host: str, reason: str, url: str) -> None:
        self.recorded.append(host)


def _blocked_web_fetch(reader: RedditReader, skips: _Skips):  # type: ignore[no-untyped-def]
    fetcher = WebFetcher(transport=httpx.MockTransport(lambda _r: httpx.Response(403)))
    return build_web_handlers(
        SearxngClient(""),
        fetcher,
        domain_skips=skips,  # type: ignore[arg-type]
        reddit=reader,
    )["web_fetch"]


async def test_with_a_key_reddit_is_never_skip_listed_after_an_api_miss() -> None:
    """The API missed and the page fallback hit Reddit's 403: recording that would drop
    Reddit from web_search for a day while the API still reads it."""
    skips = _Skips(set())
    fetch = _blocked_web_fetch(_reader(_Reddit(api_status=503)), skips)
    out = str(await fetch({"url": "https://www.reddit.com/r/flightradar24/new/"}, _ctx()))
    assert "Reddit API unavailable" in out
    assert skips.recorded == []


async def test_with_a_key_a_skip_listed_reddit_is_not_short_circuited() -> None:
    """The API missed on a skip-listed Reddit: the model hears why, not "being skipped"."""
    skips = _Skips({"www.reddit.com", "reddit.com"})
    fetch = _blocked_web_fetch(_reader(_Reddit(api_status=503)), skips)
    out = str(await fetch({"url": "https://www.reddit.com/r/flightradar24/new/"}, _ctx()))
    assert "Reddit API unavailable" in out and "being skipped" not in out


async def test_without_a_key_reddit_is_skip_listed_like_any_site() -> None:
    skips = _Skips(set())
    fetch = _blocked_web_fetch(_reader(_Reddit(), creds=("", "")), skips)
    await fetch({"url": "https://www.reddit.com/r/flightradar24/new/"}, _ctx())
    assert skips.recorded == ["www.reddit.com"]


async def test_extract_without_find_keeps_its_error() -> None:
    fetch = _web_fetch(_reader(_Reddit()), [])
    out = str(await fetch({"url": "https://redd.it/1ys765f", "extract": True}, _ctx()))
    assert "needs a find pattern" in out
