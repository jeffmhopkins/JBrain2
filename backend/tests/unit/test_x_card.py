"""The on-box X post-card fetcher (docs/reference/ASSISTANT.md "The chat's X post cards").
HTTP is faked via MockTransport; the SSRF DNS check is skipped under an injected
transport."""

import json

import httpx
import pytest

from jbrain.web.x_card import XCardFetcher, XPostMeta, XUnavailable, post_id_of, valid_id

_ID = "1870000000000000001"


def _fetcher(handle) -> XCardFetcher:  # type: ignore[no-untyped-def]
    return XCardFetcher(transport=httpx.MockTransport(handle))


def test_valid_id_is_a_snowflake() -> None:
    assert valid_id("20")
    assert valid_id(_ID)
    assert not valid_id("0")
    assert not valid_id("020")
    assert not valid_id("12345678901234567890")
    assert not valid_id("12a")
    assert not valid_id("20\n")
    assert not valid_id("../20")


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        (f"https://x.com/BashaReport/status/{_ID}", _ID),
        (f"https://twitter.com/jack/status/{_ID}?s=20", _ID),
        (f"https://mobile.x.com/a/status/{_ID}/video/1", _ID),
        (f"https://x.com/i/status/{_ID}", _ID),
        (f"https://x.com/i/web/status/{_ID}", _ID),
        (f"x.com/a/statuses/{_ID}", _ID),
        ("https://x.com/BashaReport", None),
        ("https://x.com/search?q=iran", None),
        (f"https://x.com.evil.example/a/status/{_ID}", None),
        (f"https://nitter.net/a/status/{_ID}", None),
        ("https://x.com/a/status/notanid", None),
    ],
)
def test_post_id_of(link: str, expected: str | None) -> None:
    assert post_id_of(link) == expected


async def test_meta_reads_oembed_from_the_fixed_host() -> None:
    seen: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        body = {
            "author_name": "  Basha   Report ",
            "author_url": "https://x.com/BashaReport",
            "html": (
                '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">Footage over '
                'Iraq<br>&amp; more <a href="https://t.co/x">pic.twitter.com/AbC</a></p>'
                '&mdash; Basha (@BashaReport) <a href="https://x.com/a">Jan 1</a></blockquote>'
            ),
        }
        return httpx.Response(200, content=json.dumps(body))

    meta = await _fetcher(handle).meta(_ID)
    assert meta == XPostMeta(
        author="Basha Report", handle="BashaReport", text="Footage over Iraq & more", media=True
    )
    assert seen[0].host == "publish.x.com"
    assert seen[0].path == "/oembed"
    assert seen[0].params["url"] == f"https://x.com/i/status/{_ID}"
    assert seen[0].params["dnt"] == "true"


async def test_meta_without_text_or_media_still_names_the_author() -> None:
    body = {"author_name": "", "author_url": "https://x.com/jack", "html": "<blockquote/>"}
    meta = await _fetcher(lambda _r: httpx.Response(200, content=json.dumps(body))).meta("20")
    assert meta == XPostMeta(author="jack", handle="jack", text="", media=False)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401),
        httpx.Response(404, content=b"Not Found"),
        httpx.Response(301, headers={"location": "https://evil.example/"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, content=b"[1, 2]"),
        httpx.Response(200, content=json.dumps({"type": "rich"}).encode()),
        httpx.Response(200, content=json.dumps({"author_url": "https://x.com/a/b/c"}).encode()),
        httpx.Response(200, content=b"{" + b" " * 70_000 + b"}"),
    ],
)
async def test_meta_misses_are_none(response: httpx.Response) -> None:
    assert await _fetcher(lambda _r: response).meta(_ID) is None


async def test_meta_refuses_a_bad_id_without_a_request() -> None:
    def handle(_r: httpx.Request) -> httpx.Response:
        raise AssertionError("no request for a malformed id")

    assert await _fetcher(handle).meta("not-an-id") is None


async def test_an_outage_is_unavailable_not_a_miss() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    for handle in (
        down,
        lambda _r: httpx.Response(503),
        lambda _r: httpx.Response(429),
        lambda _r: httpx.Response(403),
    ):
        with pytest.raises(XUnavailable):
            await _fetcher(handle).meta(_ID)
