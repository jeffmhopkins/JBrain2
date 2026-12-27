"""The T1 umbrellas (TOOL_CATALOG_PLAN.md §11): `weather` picks forecast, history or storm by
`when`, and `news` picks the curated feeds by `category`, else a search."""

from __future__ import annotations

import httpx
import pytest

from jbrain.agent.loop import ToolContext
from jbrain.agent.retired_tools import refusal
from jbrain.agent.weathertools import build_weather_umbrella
from jbrain.agent.webtools import build_web_handlers
from jbrain.db.session import SessionContext
from jbrain.web.fetch import WebFetcher
from jbrain.web.search import SearxngClient

CTX = ToolContext(session=SessionContext(principal_kind="owner"), scopes=())


def _weather() -> tuple[dict, list[tuple[str, dict]]]:
    seen: list[tuple[str, dict]] = []

    def fake(name: str):
        async def handler(arguments: dict, ctx: ToolContext) -> str:
            seen.append((name, arguments))
            return name

        return handler

    tool = build_weather_umbrella(fake("forecast"), fake("history"), fake("storm"))
    return tool, seen


@pytest.mark.parametrize(
    ("arguments", "picked", "rng"),
    [
        ({}, "forecast", "today"),
        ({"when": "today"}, "forecast", "today"),
        ({"when": "week"}, "forecast", "week"),
        ({"when": "Past", "start_date": "2026-07-01"}, "history", None),
        ({"start_date": "2026-07-01", "end_date": "2026-07-31"}, "history", None),
        ({"when": "storm", "location": "Tampa"}, "storm", None),
        ({"when": "hurricane"}, "storm", None),
        ({"range": "week"}, "forecast", "week"),
        ({"when": "history", "start_date": "2026-07-01"}, "history", None),
        ({"when": "now"}, "forecast", "now"),
    ],
)
async def test_weather_routes_by_when(arguments: dict, picked: str, rng: str | None) -> None:
    tool, seen = _weather()
    assert await tool["weather"](arguments, CTX) == picked
    name, passed = seen[-1]
    assert name == picked
    if rng is not None:
        assert passed["range"] == rng


@pytest.mark.parametrize("when", ["today", "week", "storm"])
async def test_weather_passes_show_through(when: str) -> None:
    tool, seen = _weather()
    await tool["weather"]({"when": when, "show": False}, CTX)
    assert seen[-1][1]["show"] is False


async def test_news_with_a_category_reads_the_feeds_and_without_one_searches() -> None:
    handlers = build_web_handlers(SearxngClient(""), WebFetcher())  # no feeds wired
    assert "news_search" not in handlers and "news_feed" not in handlers
    feed = str(await handlers["news"]({"category": "space"}, CTX))
    assert "feeds are not configured" in feed
    empty = str(await handlers["news"]({"query": " "}, CTX))
    assert "needs a `query`" in empty


async def test_an_unknown_when_names_the_choices_rather_than_guessing() -> None:
    tool, seen = _weather()
    out = await tool["weather"]({"when": "fortnight"}, CTX)
    assert "today, week, past or storm" in str(out) and not seen


async def test_a_category_with_a_query_searches_when_the_feeds_are_off() -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params.get("q", ""))
        return httpx.Response(200, json={"results": []})

    searx = SearxngClient("http://searxng:8080", transport=httpx.MockTransport(answer))
    handlers = build_web_handlers(searx, WebFetcher())  # no feeds wired
    out = str(await handlers["news"]({"category": "space", "query": "launch"}, CTX))
    assert "feeds are not configured" not in out
    assert asked and set(asked) == {"launch"}


def test_a_retired_tool_refusal_names_its_replacement_only_to_a_holder() -> None:
    assert refusal("hurricane", {"weather"}) == (
        "tool not available: hurricane. It was folded into `weather` with `when: storm`; "
        "call that instead."
    )
    assert refusal("news_feed", {"weather"}) == "tool not available: news_feed"
    assert refusal("render_html", {"canvas"}) == "tool not available: render_html"
