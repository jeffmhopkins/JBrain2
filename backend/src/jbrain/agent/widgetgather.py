"""A `fixed` research helper's gather (WIDGET_HELPERS_PLAN.md §3.2): the box itself news-searches
each approved query word for word, takes the top hits once each and opens them to text. No model
chooses a query or a page, so the only words that leave the box are the ones the owner allowed
on the card. That is what lets a health, finance or location widget have a helper at all.

The result has the shape a sub-agent's turn has (findings, web steps, no reasoning), so the fill,
its checks and the helper's chat treat both modes the same.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Protocol

import structlog

from jbrain.agent.widgetresearch import Research

if TYPE_CHECKING:
    from collections.abc import Sequence

log = structlog.get_logger()

HITS_PER_QUERY: Final = 3
# Every page's text together, as daily_briefing reads: enough for ten short rows.
GATHER_CHARS: Final = 40_000
FETCH_AT_ONCE: Final = 3
# One page's own bound: a slow escalation through the fetch fallbacks loses that page only, not
# the run's whole read to the wall clock.
PAGE_SECONDS: Final = 60


class _Hit(Protocol):
    @property
    def title(self) -> str: ...
    @property
    def url(self) -> str: ...


class _Results(Protocol):
    @property
    def hits(self) -> Sequence[_Hit]: ...


class Searcher(Protocol):
    async def search_news(
        self, query: str, *, time_range: str = ..., limit: int = ...
    ) -> Sequence[_Hit]: ...

    async def search(self, query: str, limit: int) -> _Results: ...


class _Fetched(Protocol):
    @property
    def title(self) -> str: ...
    @property
    def text(self) -> str: ...
    @property
    def gated(self) -> bool: ...
    @property
    def js_shell(self) -> bool: ...


class Fetcher(Protocol):
    async def fetch(self, url: str) -> _Fetched: ...


@dataclass
class Gathered:
    """What a `fixed` run read: the pages' text for the fill, and one `web_fetch` step per page
    for the box's record of its reach (`widgetresearch.gathered`)."""

    findings: str
    tools: list[dict[str, Any]] = field(default_factory=list)


async def _hits(searcher: Searcher, query: str) -> list[_Hit]:
    """The day's news for one query, else the web's: a quiet topic still finds its pages."""
    try:
        found = list(await searcher.search_news(query, time_range="day", limit=HITS_PER_QUERY * 2))
        if not found:
            found = list((await searcher.search(query, HITS_PER_QUERY * 2)).hits)
    except Exception as exc:  # noqa: BLE001 — one query's miss leaves the others
        log.info("widget.gather_search_failed", error=repr(exc))
        return []
    return found


async def gather(spec: Research, searcher: Searcher, fetcher: Fetcher) -> Gathered:
    """Search each approved query, open the top hits once each (https only), and hand back their
    text within `GATHER_CHARS`, in query order."""
    picked: dict[str, str] = {}
    for found in await asyncio.gather(*(_hits(searcher, q) for q in spec.queries)):
        taken = 0
        for hit in found:
            url = str(hit.url or "")
            if not url.lower().startswith("https://") or url in picked:
                continue
            picked[url] = str(hit.title or "")
            taken += 1
            if taken == HITS_PER_QUERY:
                break
    gate = asyncio.Semaphore(FETCH_AT_ONCE)
    share = GATHER_CHARS // max(len(picked), 1)

    async def _open(url: str) -> tuple[str, str, str] | None:
        async with gate:
            try:
                async with asyncio.timeout(PAGE_SECONDS):
                    page = await fetcher.fetch(url)
            except Exception as exc:  # noqa: BLE001 — a page that won't open is skipped
                log.info("widget.gather_fetch_failed", error=repr(exc))
                return None
        if page.gated or page.js_shell:
            # A location gate or an unrendered shell is not the page: nothing to cite.
            return None
        text = (page.text or "").strip()
        return (url, page.title or picked[url], text[:share]) if text else None

    opened = [p for p in await asyncio.gather(*(_open(u) for u in picked)) if p is not None]
    parts, tools = [], []
    for n, (url, title, text) in enumerate(opened, 1):
        parts.append(f"[{n}] {title}\n{text}")
        # The transcript's own step shape, so the helper's chat replays it as a finished read.
        tools.append(
            {
                "id": f"gather-{n}",
                "name": "web_fetch",
                "ok": True,
                "summary": title,
                "sources": [],
                "web_sources": [{"url": url, "title": title, "read": True}],
            }
        )
    return Gathered("\n\n".join(parts), tools)
