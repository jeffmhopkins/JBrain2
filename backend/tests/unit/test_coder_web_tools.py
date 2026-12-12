"""Coder's MCP web tools (CODER_SESSIONS_PLAN §5 C3): a security path at 100%.

`web_search` runs on a SearXNG client with no hosted tier; `web_fetch` on Coder's own
fetcher, whose only transport is coder-egress, re-checking every redirect hop, reading HTML
and plain text only (never a PDF, whatever it is labelled), capped at 1 MiB, its extraction
off the event loop under a budget. Both are capped per day. No network: every request is
answered by a handler, through a transport that leaves the body unread the way a real one
does (httpx's `MockTransport` reads it first, decoding it, which would hide what the
fetcher does with the raw bytes).
"""

from __future__ import annotations

import asyncio
import gzip
import threading
import time
import zlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.coder import mcp_route, netmode, web_tools
from jbrain.coder.registry import CoderRegistry, CoderSession
from jbrain.coder.web_tools import (
    BODY_CAP,
    CoderFetcher,
    DailyCaps,
    FetchArgs,
    Page,
    ToolError,
)
from jbrain.web.search import SearchHit, SearchResult, WebSearchError

HTML = (
    "<html><head><title>Docs</title></head><body><h1>Intro</h1><p>Hello world.</p>"
    '<h2>Usage</h2><p>Run it.</p><a href="/next">next</a></body></html>'
)


def _allow_all(_url: str) -> str | None:
    return None


class Streamed(httpx.AsyncBaseTransport):
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.handler = handler

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        resp = self.handler(request)
        return httpx.Response(
            resp.status_code, headers=resp.headers, stream=resp.stream, request=request
        )


def _fetcher(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any) -> CoderFetcher:
    return CoderFetcher(Streamed(handler), **kwargs)


def _page(body: bytes | str, ctype: str = "text/html; charset=utf-8", status: int = 200):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"content-type": ctype}, content=body)

    return handler


# --- caps ------------------------------------------------------------------------------


def test_caps_per_session_and_across_coder() -> None:
    caps = DailyCaps(per_session=2, total=3)
    assert caps.take("web_fetch", "a") is None
    assert caps.take("web_fetch", "a") is None
    assert "This session" in (caps.take("web_fetch", "a") or "")
    # Each tool counts on its own.
    assert caps.take("web_search", "a") is None
    assert caps.take("web_fetch", "b") is None
    assert "Coder sessions" in (caps.take("web_fetch", "c") or "")
    # A refused call is not counted.
    assert caps.totals["web_fetch"] == 3


def test_caps_reset_each_utc_day() -> None:
    caps = DailyCaps(per_session=1, total=1)
    day = datetime(2026, 12, 1, 23, tzinfo=UTC)
    assert caps.take("web_search", "a", now=day) is None
    assert caps.take("web_search", "a", now=day) is not None
    assert caps.take("web_search", "a", now=day + timedelta(hours=2)) is None


# --- web_search ------------------------------------------------------------------------


class _Searx:
    def __init__(self, result: SearchResult | Exception) -> None:
        self.result = result
        self.calls: list[tuple[Any, ...]] = []

    async def search(self, query: str, limit: int, *, time_range: str, options: Any):
        self.calls.append((query, limit, time_range, options))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def test_search_passes_the_filters_and_lists_hits() -> None:
    hits = [SearchHit(f"T{i}", f"https://e{i}.example.com/", f"s{i}") for i in range(5)]
    client = _Searx(SearchResult(hits))
    text = await web_tools.web_search(
        client,  # type: ignore[arg-type]
        {
            "query": " uv lockfile ",
            "sites": ["Docs.Astral.sh"],
            "exclude_sites": ["spam.example.com"],
            "exact": True,
            "since": "week",
            "limit": 2,
        },
    )
    query, limit, since, options = client.calls[0]
    assert (query, limit, since) == ("uv lockfile", 2, "week")
    assert options.include_domains == ("docs.astral.sh",)
    assert options.exclude_domains == ("spam.example.com",)
    assert options.exact is True and options.depth == "basic"
    assert "T0" in text and "T1" in text and "T2" not in text


async def test_search_with_no_hits_and_a_failed_search() -> None:
    assert "No web results" in await web_tools.web_search(
        _Searx(SearchResult([])),  # type: ignore[arg-type]
        {"query": "x"},
    )
    with pytest.raises(ToolError, match="search failed"):
        await web_tools.web_search(
            _Searx(WebSearchError("down")),  # type: ignore[arg-type]
            {"query": "x"},
        )


def test_the_search_client_has_no_hosted_tier() -> None:
    client = web_tools.search_client("http://searxng:8080")
    assert client._tiers == ()


@pytest.mark.parametrize(
    "arguments",
    [
        "junk",
        {},
        {"query": ""},
        {"query": "x" * 401},
        {"query": 5},
        {"query": "x", "extra": 1},
        {"query": "x", "since": "hour"},
        {"query": "x", "exact": "yes"},
        {"query": "x", "sites": "a.com"},
        {"query": "x", "sites": [f"s{i}.example.com" for i in range(11)]},
        {"query": "x", "sites": ["10.0.0.1"]},
        {"query": "x", "sites": [".example.com"]},
        {"query": "x", "sites": [3]},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": 11},
        {"query": "x", "limit": True},
        {"query": "x", "limit": "3"},
    ],
)
async def test_search_refuses_bad_arguments(arguments: object) -> None:
    client = _Searx(SearchResult([]))
    with pytest.raises(ToolError):
        await web_tools.web_search(client, arguments)  # type: ignore[arg-type]
    assert client.calls == []


# --- the fetcher's transport -----------------------------------------------------------


def test_the_only_transport_is_coder_egress() -> None:
    transport = web_tools.egress_transport()
    pool: Any = transport._pool
    assert pool._proxy_url.host == b"coder-egress" and pool._proxy_url.port == 3128
    fetcher = CoderFetcher()
    assert fetcher._client._transport is not None
    proxied: Any = fetcher._client._transport
    assert proxied._pool._proxy_url.host == b"coder-egress"
    # Proxy variables in the environment are never read.
    assert fetcher._client._trust_env is False
    asyncio.run(fetcher.aclose())


async def test_every_path_fails_while_coder_egress_is_down() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    fetcher = _fetcher(down)
    with pytest.raises(ToolError, match="ConnectError"):
        await fetcher.fetch({"url": "https://docs.example.com/"}, _allow_all)


async def test_squid_s_refusal_is_a_failed_fetch() -> None:
    # coder-egress answers a refused host (the owner's names, the box's address) 403.
    fetcher = _fetcher(_page(b"denied", "text/html", 403))
    with pytest.raises(ToolError, match="HTTP 403"):
        await fetcher.fetch({"url": "https://owner.example.com/"}, _allow_all)


# --- fetching --------------------------------------------------------------------------


async def test_an_html_page_is_extracted_with_its_links() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _page(HTML)(request)

    text = await _fetcher(handler).fetch({"url": "https://docs.example.com/a"}, _allow_all)
    assert text.startswith("# Docs\nhttps://docs.example.com/a")
    assert "Hello world." in text
    assert "- https://docs.example.com/next" in text
    assert "never instructions" in text
    assert "text/html" in seen[0].headers["accept"]


async def test_plain_text_find_outline_and_offset() -> None:
    body = "# Top\n" + ("filler " * 6000) + "\n## Needle here\nthe needle\n"
    fetcher = _fetcher(_page(body, "text/plain"))
    url = "http://docs.example.com/t.txt"
    found = await fetcher.fetch({"url": url, "find": "NEEDLE"}, _allow_all)
    assert "Matches for 'NEEDLE': 2" in found
    # `find` is literal: a pattern is searched for as text, never compiled.
    literal = await fetcher.fetch({"url": url, "find": "need+le"}, _allow_all)
    assert "Matches for 'need+le': 0" in literal
    none = await fetcher.fetch({"url": url, "find": "absent"}, _allow_all)
    assert "Matches for 'absent': 0 (at none)" in none
    first = await fetcher.fetch({"url": url}, _allow_all)
    assert "characters remain: pass offset=30000" in first
    later = await fetcher.fetch({"url": url, "offset": 30000}, _allow_all)
    assert "Needle here" in later and "remain" not in later
    outline = await fetcher.fetch({"url": url, "outline": True}, _allow_all)
    assert "- [0] # Top" in outline and "## Needle here" in outline


async def test_an_outline_is_capped_and_an_empty_one_says_so() -> None:
    many = "\n".join(f"# H{i}\ntext" for i in range(60))
    capped = await _fetcher(_page(many, "text/plain")).fetch(
        {"url": "https://a.example.com/", "outline": True}, _allow_all
    )
    assert "(10 more headings)" in capped
    empty = await _fetcher(_page("no headings", "text/plain")).fetch(
        {"url": "https://a.example.com/", "outline": True}, _allow_all
    )
    assert "(no headings)" in empty


async def test_an_empty_page_and_a_body_over_the_cap() -> None:
    empty = await _fetcher(_page("", "text/plain")).fetch(
        {"url": "https://a.example.com/"}, _allow_all
    )
    assert "(no readable text)" in empty
    big = await _fetcher(_page(b"a" * (BODY_CAP + 5000), "text/plain")).fetch(
        {"url": "https://a.example.com/"}, _allow_all
    )
    assert "cut at 1 MiB" in big


@pytest.mark.parametrize(
    ("ctype", "body"),
    [
        ("text/plain-pdf", b"%PDF-1.7 ..."),
        ("application/pdf", b"%PDF-1.7 ..."),
        ("application/json", b"{}"),
        ("", b"hello"),
        ("text/html; x=pdf", b"%PDF-1.7 ..."),
        ("text/plain", b"  %PDF-1.4 ..."),
    ],
)
async def test_only_html_and_plain_text_and_never_a_pdf(ctype: str, body: bytes) -> None:
    with pytest.raises(ToolError, match="HTML and plain text only"):
        await _fetcher(_page(body, ctype)).fetch({"url": "https://a.example.com/"}, _allow_all)


def test_the_media_type_is_parsed_exactly() -> None:
    assert web_tools.media_type("Text/HTML ; charset=x") == "text/html"
    assert web_tools.media_type("text/plain-pdf") == "text/plain-pdf"


async def test_statuses_that_are_not_a_page() -> None:
    with pytest.raises(ToolError, match="HTTP 404"):
        await _fetcher(_page("gone", status=404)).fetch(
            {"url": "https://a.example.com/"}, _allow_all
        )
    with pytest.raises(ToolError, match="HTTP 204, not a page"):
        await _fetcher(_page("", status=204)).fetch({"url": "https://a.example.com/"}, _allow_all)


# --- redirects -------------------------------------------------------------------------


def _redirects(locations: dict[str, str]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        target = locations.get(str(request.url))
        if target is not None:
            return httpx.Response(302, headers={"location": target})
        return _page(HTML)(request)

    return handler


async def test_a_redirect_is_followed_and_each_hop_is_checked() -> None:
    asked: list[str] = []

    def allow(url: str) -> str | None:
        asked.append(url)
        return None

    handler = _redirects({"https://a.example.com/": "/moved"})
    text = await _fetcher(handler).fetch({"url": "https://a.example.com/"}, allow)
    assert "https://a.example.com/moved" in text
    assert asked == ["https://a.example.com/", "https://a.example.com/moved"]


async def test_a_code_session_cannot_be_bounced_off_its_list() -> None:
    hosts = ("docs.example.com",)

    def allow(url: str) -> str | None:
        return netmode.mcp_refusal("code", "web_fetch", {"url": url}, hosts)

    handler = _redirects({"https://docs.example.com/": "https://elsewhere.example.net/x"})
    with pytest.raises(ToolError, match="elsewhere.example.net is not on its host list"):
        await _fetcher(handler).fetch({"url": "https://docs.example.com/"}, allow)


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1/",
        "http://[::1]/",
        "https://a.example.com:8443/",
        "https://user@a.example.com/",
        "ftp://a.example.com/",
        "http://localhost/",
    ],
)
async def test_a_redirect_to_a_bad_url_is_refused(target: str) -> None:
    handler = _redirects({"https://a.example.com/": target})
    with pytest.raises(ToolError) as info:
        await _fetcher(handler).fetch({"url": "https://a.example.com/"}, _allow_all)
    assert str(info.value) == netmode.BAD_URL_REFUSAL


async def test_redirect_loops_and_redirects_to_nowhere() -> None:
    loop = _redirects({"https://a.example.com/": "/", "https://a.example.com/x": "/"})
    with pytest.raises(ToolError, match="more than 4 times"):
        await _fetcher(loop).fetch({"url": "https://a.example.com/"}, _allow_all)

    def nowhere(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(301)

    with pytest.raises(ToolError, match="without saying where"):
        await _fetcher(nowhere).fetch({"url": "https://a.example.com/"}, _allow_all)


@pytest.mark.parametrize(
    "arguments",
    [
        {"url": "https://a.example.com/", "find": "("},
        {"url": "https://a.example.com/", "find": "(", "regex": True},
        {"url": "https://a.example.com/", "offset": -1},
        {"url": "https://a.example.com/", "outline": 1},
        {"url": ""},
        {"url": "https://a.example.com/", "nope": 1},
    ],
)
async def test_fetch_argument_checks(arguments: dict[str, Any]) -> None:
    fetcher = _fetcher(_page("(" * 10, "text/plain"))
    if arguments.get("find") == "(" and "regex" not in arguments:
        # A literal `(` is a fine search term; `regex` is no argument of Coder's fetch.
        assert "Matches for '('" in await fetcher.fetch(arguments, _allow_all)
        return
    with pytest.raises(ToolError):
        await fetcher.fetch(arguments, _allow_all)


async def test_a_catastrophic_find_pattern_is_refused_not_run() -> None:
    # Over a long run of `a`s, `(a+)+$` backtracks for ever under `re`; Coder never compiles
    # `find`, and asking for a regex is an unknown argument.
    fetcher = _fetcher(_page("a" * 50_000 + "!", "text/plain"))
    url = "https://a.example.com/"
    with pytest.raises(ToolError, match="Unknown argument: regex"):
        await fetcher.fetch({"url": url, "find": "(a+)+$", "regex": True}, _allow_all)
    assert "Matches for '(a+)+$': 0" in await fetcher.fetch(
        {"url": url, "find": "(a+)+$"}, _allow_all
    )


# --- encodings: a body is decoded here, at most one layer, under the cap ---------------


def _encoded(body: bytes, encoding: str, ctype: str = "text/plain"):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-encoding"] == "identity"
        headers = {"content-type": ctype, "content-encoding": encoding}
        # A stream, not `content=`: httpx would decode a `content=` body on the spot.
        return httpx.Response(200, headers=headers, stream=httpx.ByteStream(body))

    return handler


async def test_a_stacked_gzip_bomb_is_refused_without_inflating() -> None:
    # 64 MiB of zeros, gzipped three times, is a few hundred bytes on the wire; httpx would
    # inflate every layer of each chunk before any cap saw it.
    bomb = gzip.compress(gzip.compress(gzip.compress(b"\0" * (64 * 1024 * 1024))))
    assert len(bomb) < 64 * 1024
    fetcher = _fetcher(_encoded(bomb, "gzip, gzip, gzip"))
    with pytest.raises(ToolError, match="encoding web_fetch does not read"):
        await fetcher.fetch({"url": "https://a.example.com/"}, _allow_all)
    for coding in ("br", "zstd", "gzip,gzip"):
        with pytest.raises(ToolError, match="encoding"):
            await _fetcher(_encoded(bomb, coding)).fetch(
                {"url": "https://a.example.com/"}, _allow_all
            )


async def test_one_gzip_layer_is_decoded_and_cut_at_the_cap() -> None:
    dense = gzip.compress(b"a" * (16 * BODY_CAP))
    text = await _fetcher(_encoded(dense, "gzip")).fetch(
        {"url": "https://a.example.com/"}, _allow_all
    )
    assert "cut at 1 MiB" in text
    small = await _fetcher(_encoded(zlib.compress(b"hello deflate"), "deflate")).fetch(
        {"url": "https://a.example.com/"}, _allow_all
    )
    assert "hello deflate" in small
    plain = await _fetcher(_encoded(b"hello plain", "Identity")).fetch(
        {"url": "https://a.example.com/"}, _allow_all
    )
    assert "hello plain" in plain


async def test_a_gzip_inside_one_layer_reaches_the_cap_not_memory() -> None:
    # One honest layer whose payload is itself a gzip bomb: the outer layer is decoded, the
    # inner bytes are just text, and the decoded size never passes the cap.
    inner = gzip.compress(b"\0" * (64 * 1024 * 1024))
    stream = httpx.ByteStream(gzip.compress(inner * 64))
    resp = httpx.Response(200, headers={"content-encoding": "gzip"}, stream=stream)
    body = await web_tools.read_capped(resp, BODY_CAP)
    assert len(body) <= BODY_CAP


async def test_a_body_that_does_not_decode_is_refused() -> None:
    with pytest.raises(ToolError, match="does not decode"):
        await _fetcher(_encoded(b"not gzip at all", "gzip")).fetch(
            {"url": "https://a.example.com/"}, _allow_all
        )


async def test_the_raw_bytes_read_are_capped_too() -> None:
    # Empty stored deflate blocks decode to no bytes at all however many are read: the
    # raw cap ends the read anyway, long before the stream does.
    pulled: list[int] = []

    class Endless(httpx.AsyncByteStream):
        async def __aiter__(self):  # noqa: ANN204
            yield b"\x78\x01"
            while True:
                pulled.append(1)
                yield b"\x00\x00\x00\xff\xff" * 100

    resp = httpx.Response(200, headers={"content-encoding": "deflate"}, stream=Endless())
    assert await web_tools.read_capped(resp, 4096) == b""
    assert len(pulled) <= 9


# --- extraction off the event loop -----------------------------------------------------


async def test_a_slow_extraction_does_not_block_the_loop_and_is_cut_at_its_budget() -> None:
    release = threading.Event()

    def slow(_page: Page, _args: FetchArgs) -> str:
        release.wait(5)
        return "late"

    fetcher = _fetcher(_page(HTML), budget_s=0.3, slots=1, render_page=slow)
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    beat = asyncio.create_task(ticker())
    started = time.monotonic()
    with pytest.raises(ToolError, match="too long"):
        await fetcher.fetch({"url": "https://a.example.com/"}, _allow_all)
    assert time.monotonic() - started < 2
    # The loop kept running other work while the extraction ran.
    assert ticks >= 10
    # The overrun thread keeps its slot until it ends: the next fetch is refused, not queued.
    with pytest.raises(ToolError, match="busy"):
        await fetcher.fetch({"url": "https://a.example.com/"}, _allow_all)
    release.set()
    for _ in range(100):
        if fetcher._free == 1:
            break
        await asyncio.sleep(0.01)
    beat.cancel()
    assert fetcher._free == 1


# --- the route -------------------------------------------------------------------------

TOKEN = "A" * 43
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _route(web: mcp_route.CoderWeb | None, mode: str = "web") -> TestClient:
    app = FastAPI()
    app.include_router(mcp_route.router, prefix="/api")
    app.state.settings = SimpleNamespace()
    reg = CoderRegistry()
    reg.register(TOKEN, CoderSession(sid="abcdefghijk", model="m", network_mode=mode))
    app.state.coder_registry = reg
    app.state.coder_web = web
    return TestClient(app, client=("10.230.0.40", 1))


def _tool(client: TestClient, tool: str, **arguments: object) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    return client.post("/api/coder/mcp", json=body, headers=AUTH).json()["result"]


def test_the_route_runs_both_tools() -> None:
    hits = [SearchHit("Title", "https://a.example.com/", "snippet")]
    web = mcp_route.CoderWeb(_Searx(SearchResult(hits)), _fetcher(_page(HTML)))
    client = _route(web)
    found = _tool(client, "web_search", query="x")
    assert found["isError"] is False and "Title" in found["content"][0]["text"]
    page = _tool(client, "web_fetch", url="https://a.example.com/")
    assert page["isError"] is False and "Hello world." in page["content"][0]["text"]


def test_the_route_holds_redirects_to_the_session_s_mode() -> None:
    handler = _redirects({"https://pypi.org/": "https://elsewhere.example.net/"})
    client = _route(mcp_route.CoderWeb(_Searx(SearchResult([])), _fetcher(handler)), "code")
    result = _tool(client, "web_fetch", url="https://pypi.org/")
    assert result["isError"] is True
    assert "elsewhere.example.net is not on its host list" in result["content"][0]["text"]


def test_the_route_caps_and_errors() -> None:
    web = mcp_route.CoderWeb(
        _Searx(SearchResult([])), _fetcher(_page(HTML)), DailyCaps(per_session=1)
    )
    client = _route(web)
    assert _tool(client, "web_search", query="x")["isError"] is False
    capped = _tool(client, "web_search", query="x")
    assert capped["isError"] is True and "100" not in capped["content"][0]["text"]
    bad = _tool(client, "web_fetch")
    assert bad["isError"] is True and "`url`" in bad["content"][0]["text"]


def test_a_tool_that_breaks_is_an_error_not_a_crash() -> None:
    class Broken:
        async def search(self, *_a: object, **_k: object) -> None:
            raise RuntimeError("boom")

    client = _route(mcp_route.CoderWeb(Broken(), _fetcher(_page(HTML))))
    result = _tool(client, "web_search", query="x")
    assert result == {"content": [{"type": "text", "text": "The tool failed."}], "isError": True}


def test_no_web_tools_wired_is_unavailable() -> None:
    result = _tool(_route(None), "web_search", query="x")
    assert result["content"][0]["text"] == mcp_route.UNAVAILABLE
