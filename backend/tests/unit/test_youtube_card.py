"""The on-box YouTube link-card fetcher (docs/reference/ASSISTANT.md "The chat's YouTube link
cards"). HTTP is faked via MockTransport; the SSRF DNS check is skipped under an injected
transport."""

import json

import httpx
import pytest

from jbrain.web.youtube_card import (
    YouTubeCardFetcher,
    YouTubeMeta,
    YouTubeUnavailable,
    valid_id,
)

_ID = "HP8cnsgYsn8"
_JPEG = b"\xff\xd8\xff" + b"\x00" * 64


def _fetcher(handle) -> YouTubeCardFetcher:  # type: ignore[no-untyped-def]
    return YouTubeCardFetcher(transport=httpx.MockTransport(handle))


def test_valid_id_is_exactly_youtubes_alphabet() -> None:
    assert valid_id(_ID)
    assert valid_id("C0QiKXg-zwU")
    assert not valid_id("short")
    assert not valid_id("HP8cnsgYsn8x")
    assert not valid_id("../../etc/p")
    assert not valid_id("HP8cnsg%2Fn8")
    assert not valid_id("HP8cnsgYsn8\n")


async def test_meta_reads_oembed_from_the_fixed_host() -> None:
    seen: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        body = {"title": "  Starship   Flight 16 ", "author_name": "NASASpaceflight"}
        return httpx.Response(200, content=json.dumps(body))

    meta = await _fetcher(handle).meta(_ID)
    assert meta == YouTubeMeta(title="Starship Flight 16", author="NASASpaceflight")
    assert seen[0].host == "www.youtube.com"
    assert seen[0].path == "/oembed"
    assert seen[0].params["url"] == f"https://www.youtube.com/watch?v={_ID}"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401),
        httpx.Response(404, content=b"Not Found"),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, content=b"[1, 2]"),
        httpx.Response(200, content=json.dumps({"type": "video"}).encode()),
        httpx.Response(200, content=b"{" + b" " * 70_000 + b"}"),
    ],
)
async def test_meta_misses_are_none(response: httpx.Response) -> None:
    assert await _fetcher(lambda _r: response).meta(_ID) is None


async def test_meta_refuses_a_bad_id_without_a_request() -> None:
    def handle(_r: httpx.Request) -> httpx.Response:
        raise AssertionError("no request for a malformed id")

    assert await _fetcher(handle).meta("not-an-id") is None
    assert await _fetcher(handle).thumbnail("not-an-id") is None


async def test_an_outage_is_unavailable_not_a_miss() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    for handle in (down, lambda _r: httpx.Response(503), lambda _r: httpx.Response(429)):
        with pytest.raises(YouTubeUnavailable):
            await _fetcher(handle).meta(_ID)
        with pytest.raises(YouTubeUnavailable):
            await _fetcher(handle).thumbnail(_ID)


async def test_thumbnail_serves_only_jpeg_from_the_cdn() -> None:
    seen: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, content=_JPEG)

    assert await _fetcher(handle).thumbnail(_ID) == _JPEG
    assert str(seen[0]) == f"https://i.ytimg.com/vi/{_ID}/hqdefault.jpg"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, content=_JPEG),
        httpx.Response(200, content=b""),
        httpx.Response(200, content=b"<html>nope</html>"),
        httpx.Response(200, content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 16),
        httpx.Response(200, content=b"\xff\xd8\xff" + b"\x00" * 200_000),
    ],
)
async def test_thumbnail_refuses_anything_else(response: httpx.Response) -> None:
    assert await _fetcher(lambda _r: response).thumbnail(_ID) is None
