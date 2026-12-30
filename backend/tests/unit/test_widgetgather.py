"""A fixed helper's gather: the box's own search and fetch over the approved queries, word for
word, with no model choosing a query or a page (WIDGET_HELPERS_PLAN.md §3.2, W3)."""

from types import SimpleNamespace
from typing import Any

from jbrain.agent import widgetgather, widgetresearch

BLOCK = {
    "name": "outlook.json",
    "mode": "fixed",
    "queries": ["flu cases county", "flu vaccine clinic"],
    "brief": "Today's flu news",
    "fields": [{"key": "headline", "type": "string", "max": 100}],
    "rows": 3,
}


async def _gather(spec: Any, searcher: object, fetcher: object) -> widgetgather.Gathered:
    """The fakes are duck-typed like the box's own clients."""
    return await widgetgather.gather(spec, searcher, fetcher)  # type: ignore[arg-type]


class Searcher:
    def __init__(self, news: dict[str, list[str]], web: dict[str, list[str]] | None = None):
        self.news, self.web = news, web or {}
        self.asked: list[str] = []

    async def search_news(self, query, *, time_range="day", limit=6):  # type: ignore[no-untyped-def]
        self.asked.append(query)
        if query == "boom":
            raise RuntimeError("down")
        return [SimpleNamespace(title=u, url=u) for u in self.news.get(query, [])]

    async def search(self, query, limit):  # type: ignore[no-untyped-def]
        return SimpleNamespace(
            hits=[SimpleNamespace(title=u, url=u) for u in self.web.get(query, [])]
        )


class Fetcher:
    def __init__(self, broken: set[str] | None = None) -> None:
        self.broken = broken or set()
        self.fetched: list[str] = []

    async def fetch(self, url):  # type: ignore[no-untyped-def]
        self.fetched.append(url)
        if url in self.broken:
            raise RuntimeError("nope")
        return SimpleNamespace(
            title=f"T {url}", text=f"body of {url}", gated=url.endswith("/gate"), js_shell=False
        )


async def test_it_searches_each_query_word_for_word_and_reads_the_top_pages_once() -> None:
    spec = widgetresearch.parse(BLOCK, domain="health")
    searcher = Searcher(
        {
            "flu cases county": [f"https://a.com/{i}" for i in range(5)] + ["http://plain.com/x"],
            "flu vaccine clinic": ["https://a.com/0", "https://b.com/1", "https://b.com/gate"],
        }
    )
    fetcher = Fetcher(broken={"https://a.com/1"})
    got = await _gather(spec, searcher, fetcher)
    assert searcher.asked == ["flu cases county", "flu vaccine clinic"]
    # Three a query at most, https only, each page once.
    assert fetcher.fetched == [
        "https://a.com/0",
        "https://a.com/1",
        "https://a.com/2",
        "https://b.com/1",
        "https://b.com/gate",
    ]
    # A location gate is not the page: it is never numbered or cited.
    pages = widgetresearch.gathered(got.tools)
    assert [p.url for p in pages] == ["https://a.com/0", "https://a.com/2", "https://b.com/1"]
    # The findings number the pages as the fill lists them.
    assert got.findings.startswith("[1] T https://a.com/0\nbody of https://a.com/0")
    assert "[3] T https://b.com/1" in got.findings


async def test_a_quiet_query_falls_back_to_the_web_and_a_failed_one_to_nothing() -> None:
    spec = widgetresearch.parse({**BLOCK, "queries": ["quiet", "boom"]}, domain="finance")
    got = await _gather(spec, Searcher({}, {"quiet": ["https://c.com/q"]}), Fetcher())
    assert [t["web_sources"][0]["url"] for t in got.tools] == ["https://c.com/q"]


async def test_the_gather_stays_within_its_characters() -> None:
    class Long(Fetcher):
        async def fetch(self, url):  # type: ignore[no-untyped-def]
            return SimpleNamespace(title="t", text="x" * 100_000, gated=False, js_shell=False)

    spec = widgetresearch.parse(BLOCK, domain="health")
    got = await _gather(
        spec, Searcher({"flu cases county": ["https://a.com/1", "https://a.com/2"]}), Long()
    )
    assert len(got.findings) <= widgetgather.GATHER_CHARS + 100
    assert isinstance(got.tools, list)


def test_its_steps_are_the_transcripts_own_shape() -> None:
    from jbrain.agent.transcript_accumulator import TranscriptAccumulator  # noqa: F401

    step = {
        "id": "gather-1",
        "name": "web_fetch",
        "ok": True,
        "summary": "t",
        "sources": [],
        "web_sources": [{"url": "https://a.com/x", "title": "t", "read": True}],
    }
    assert [p.url for p in widgetresearch.gathered([step])] == ["https://a.com/x"]
