"""jbrain.web.tavily_usage: the plan's credits read from Tavily's own `/usage`, cached per key,
with each failure named and the key sent only as a bearer header."""

import httpx
import pytest

from jbrain.web.tavily_usage import TavilyUsage, TavilyUsageReading, parse

_BODY = {
    "key": {"usage": 30, "limit": 500},
    "account": {
        "current_plan": "Researcher",
        "plan_usage": 27,
        "plan_limit": 1000,
        "paygo_usage": 3,
        "paygo_limit": 100,
    },
}


def test_parse_prefers_the_plan_over_the_key() -> None:
    r = parse(_BODY, "t")
    assert r == TavilyUsageReading(27, 1000, "Researcher", 3, 100, "t")


def test_parse_rounds_a_fractional_count() -> None:
    r = parse({"account": {"plan_usage": 150.4, "plan_limit": 1000.0}}, "t")
    assert r is not None and (r.used, r.limit) == (150, 1000)


async def test_a_key_a_header_cannot_carry_is_named_not_raised() -> None:
    usage = TavilyUsage(
        "https://api.tavily.com", transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    said = await usage.read("tvly-ab\u2019c")
    assert isinstance(said, str) and "paste it again" in said


async def test_a_slow_tavily_hits_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from jbrain.web import tavily_usage

    monkeypatch.setattr(tavily_usage, "_DEADLINE_S", 0.05)

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, json=_BODY)

    usage = TavilyUsage("https://api.tavily.com", transport=httpx.MockTransport(slow))
    assert await usage.read("k") == "Tavily did not answer in time"


def test_parse_falls_back_to_the_key_and_refuses_junk() -> None:
    assert parse({"key": {"usage": 5, "limit": None}}, "t") == TavilyUsageReading(
        5, None, "", 0, None, "t"
    )
    assert parse({"account": {"plan_usage": "many"}}, "t") is None
    assert parse([], "t") is None


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_a_reading_is_cached_and_sent_with_a_bearer_key() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_BODY)

    clock = _Clock()
    usage = TavilyUsage(
        "https://api.tavily.com/", transport=httpx.MockTransport(handle), clock=clock
    )
    first = await usage.read("tvly-k")
    assert isinstance(first, TavilyUsageReading) and first.used == 27
    await usage.read("tvly-k")
    assert len(seen) == 1
    assert seen[0].url == "https://api.tavily.com/usage"
    assert seen[0].headers["authorization"] == "Bearer tvly-k"
    clock.now = 301.0
    await usage.read("tvly-k")
    await usage.read("tvly-other")  # a new key never reads the old key's numbers
    assert len(seen) == 3


@pytest.mark.parametrize(
    ("status", "said"),
    [
        (401, "Tavily rejected the API key"),
        (429, "Tavily is rate-limiting usage checks"),
        (500, "Tavily returned HTTP 500"),
    ],
)
async def test_each_failure_reads_as_itself(status: int, said: str) -> None:
    usage = TavilyUsage(
        "https://api.tavily.com", transport=httpx.MockTransport(lambda r: httpx.Response(status))
    )
    assert await usage.read("tvly-k") == said


async def test_unreachable_and_unreadable() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    assert (
        await TavilyUsage("https://api.tavily.com", transport=httpx.MockTransport(down)).read("k")
        == "Tavily could not be reached"
    )
    garbled = httpx.MockTransport(lambda r: httpx.Response(200, content=b"<html>"))
    assert await TavilyUsage("https://api.tavily.com", transport=garbled).read("k") == (
        "Tavily's usage answer was not readable"
    )


async def test_no_key_or_no_tier_asks_nothing() -> None:
    assert await TavilyUsage("https://api.tavily.com").read("") == "no Tavily key"
    assert await TavilyUsage("").read("k") == "no Tavily key"


async def test_a_failure_is_retried_after_a_minute() -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    clock = _Clock()
    usage = TavilyUsage(
        "https://api.tavily.com", transport=httpx.MockTransport(handle), clock=clock
    )
    await usage.read("k")
    await usage.read("k")
    clock.now = 61.0
    await usage.read("k")
    assert calls == 2
