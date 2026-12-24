"""The box-wide Wikimedia gate (web/wikimedia_gate.py): parallel helpers share one budget."""

import asyncio
from email.utils import formatdate

import httpx
import pytest

from jbrain.web import wikimedia_gate
from jbrain.web.fetch import BROWSER_HEADERS, WebFetcher, WebFetchError
from jbrain.web.wikimedia_gate import WikimediaGate, lane_for, retry_after_s

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
_COMMONS_FILE = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Cheetah.jpg"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _gate(clock: _Clock | None = None) -> WikimediaGate:
    clock = clock or _Clock()

    async def sleep(seconds: float) -> None:
        clock.now += seconds

    return WikimediaGate(clock=clock, sleep=sleep)


def _fetcher(handler, gate: WikimediaGate | None = None) -> WebFetcher:  # type: ignore[no-untyped-def]
    return WebFetcher(transport=httpx.MockTransport(handler), wikimedia=gate or _gate())


def test_lanes_cover_wikimedia_hosts_only() -> None:
    assert lane_for(_COMMONS_FILE) == "media"
    assert lane_for("https://commons.wikimedia.org/wiki/File:Cheetah.jpg") == "pages"
    assert lane_for("https://en.wikipedia.org/wiki/Cheetah") == "pages"
    assert lane_for("https://example.com/wikipedia.org.jpg") is None
    assert lane_for("https://notwikipedia.org/x") is None
    assert lane_for("not a url") is None


async def test_wikimedia_gets_an_identifying_user_agent_and_others_keep_the_browser_one() -> None:
    seen: dict[str, httpx.Headers] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen[request.url.host] = request.headers
        return httpx.Response(200, content=_PNG, headers={"content-type": "image/png"})

    fetcher = _fetcher(handler)
    await fetcher.fetch_bytes(_COMMONS_FILE, as_image=True)
    await fetcher.fetch_bytes("https://example.com/a.png", as_image=True)
    wiki = seen["upload.wikimedia.org"]
    assert wiki["user-agent"].startswith("JBrain2/")
    assert "sec-fetch-dest" not in wiki
    assert seen["example.com"]["user-agent"] == BROWSER_HEADERS["User-Agent"]


async def test_one_429_benches_wikimedia_for_every_caller_until_retry_after() -> None:
    clock = _Clock()
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "60"})
        return httpx.Response(200, content=_PNG, headers={"content-type": "image/png"})

    fetcher = _fetcher(handler, _gate(clock))
    with pytest.raises(WebFetchError) as first:
        await fetcher.fetch_bytes(_COMMONS_FILE, as_image=True)
    assert first.value.status == 429
    # A sibling helper's different file is refused here, with no request sent.
    with pytest.raises(WebFetchError) as sibling:
        await fetcher.fetch_bytes(_COMMONS_FILE.replace("Cheetah", "Lion"), as_image=True)
    assert sibling.value.status == 429
    assert "rate-limiting" in str(sibling.value)
    assert len(calls) == 1
    clock.now += 61
    await fetcher.fetch_bytes(_COMMONS_FILE, as_image=True)
    assert len(calls) == 2


async def test_the_bench_is_per_lane() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "upload.wikimedia.org":
            return httpx.Response(429)
        return httpx.Response(200, content=_PNG, headers={"content-type": "image/png"})

    fetcher = _fetcher(handler)
    with pytest.raises(WebFetchError):
        await fetcher.fetch_bytes(_COMMONS_FILE, as_image=True)
    await fetcher.fetch_bytes("https://en.wikipedia.org/static/logo.png", as_image=True)


async def test_a_nearly_over_cooldown_is_waited_out_not_refused() -> None:
    clock = _Clock()
    gate = _gate(clock)
    gate.rate_limited("media", "5")
    clock.now += 2
    async with gate.slot("media"):
        pass
    assert gate.cooldown_left("media") == 0


async def test_media_downloads_never_exceed_two_at_once() -> None:
    in_flight = 0
    peak = 0
    release = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await release.wait()
        in_flight -= 1
        return httpx.Response(200, content=_PNG, headers={"content-type": "image/png"})

    fetcher = _fetcher(handler)
    tasks = [
        asyncio.create_task(fetcher.fetch_bytes(f"{_COMMONS_FILE}?n={n}", as_image=True))
        for n in range(6)
    ]
    for _ in range(20):
        await asyncio.sleep(0)
    assert in_flight == wikimedia_gate.MEDIA_SLOTS
    release.set()
    await asyncio.gather(*tasks)
    assert peak == wikimedia_gate.MEDIA_SLOTS


async def test_request_starts_are_spaced() -> None:
    clock = _Clock()
    gate = _gate(clock)
    starts: list[float] = []
    for _ in range(3):
        async with gate.slot("pages"):
            starts.append(clock.now)
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    assert all(g >= wikimedia_gate.MIN_GAP_S for g in gaps)


async def test_a_full_queue_is_refused_as_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wikimedia_gate, "QUEUE_TIMEOUT_S", 0.01)
    gate = WikimediaGate()
    held = [gate.slot("media") for _ in range(wikimedia_gate.MEDIA_SLOTS)]
    for cm in held:
        await cm.__aenter__()
    with pytest.raises(wikimedia_gate.WikimediaBusy) as busy:
        async with gate.slot("media"):
            pass
    assert busy.value.throttled is False
    for cm in held:
        await cm.__aexit__(None, None, None)


async def test_a_full_queue_reads_as_transient_not_a_429(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wikimedia_gate, "QUEUE_TIMEOUT_S", 0.01)
    gate = WikimediaGate()
    held = [gate.slot("media") for _ in range(wikimedia_gate.MEDIA_SLOTS)]
    for cm in held:
        await cm.__aenter__()
    fetcher = _fetcher(lambda r: httpx.Response(200), gate)
    with pytest.raises(WebFetchError) as err:
        await fetcher.fetch_bytes(_COMMONS_FILE, as_image=True)
    assert err.value.status is None
    assert err.value.transient
    for cm in held:
        await cm.__aexit__(None, None, None)


def test_retry_after_reads_seconds_and_dates_and_clamps() -> None:
    assert retry_after_s("120") == 120
    assert retry_after_s(None) == wikimedia_gate.DEFAULT_COOLDOWN_S
    assert retry_after_s("soon") == wikimedia_gate.DEFAULT_COOLDOWN_S
    assert retry_after_s("0") == wikimedia_gate.WAIT_OUT_S
    assert retry_after_s("99999") == wikimedia_gate.MAX_COOLDOWN_S
    now = 1_800_000_000.0
    assert retry_after_s(formatdate(now + 90, usegmt=True), now=now) == pytest.approx(90, abs=1)
