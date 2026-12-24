"""The box-wide Wikimedia gate (web/wikimedia_gate.py): parallel helpers share one budget."""

import asyncio
from email.utils import formatdate

import httpx
import pytest

from jbrain.web import wikimedia_gate
from jbrain.web.fetch import BROWSER_HEADERS, RateLimitedError, WebFetcher, WebFetchError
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


def test_a_nan_retry_after_still_benches() -> None:
    assert retry_after_s("nan") == wikimedia_gate.DEFAULT_COOLDOWN_S
    assert retry_after_s("inf") == wikimedia_gate.DEFAULT_COOLDOWN_S


class _HeldBody(httpx.AsyncByteStream):
    """A response body that streams only once `go` is set, so a download stays open."""

    def __init__(self, go: asyncio.Event, live: list[int]) -> None:
        self._go = go
        self._live = live

    async def __aiter__(self):  # type: ignore[no-untyped-def]
        self._live[0] += 1
        self._live[1] = max(self._live[1], self._live[0])
        await self._go.wait()
        self._live[0] -= 1
        yield _PNG


async def test_a_slot_is_held_until_the_download_finishes_not_just_the_headers() -> None:
    go = asyncio.Event()
    live = [0, 0]  # bodies streaming now, most at once

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, stream=_HeldBody(go, live), headers={"content-type": "image/png"}
        )

    fetcher = _fetcher(handler)
    tasks = [
        asyncio.create_task(fetcher.fetch_bytes(f"{_COMMONS_FILE}?n={n}", as_image=True))
        for n in range(5)
    ]
    for _ in range(50):
        await asyncio.sleep(0)
    assert live[0] == wikimedia_gate.MEDIA_SLOTS
    go.set()
    results = await asyncio.gather(*tasks)
    assert all(body == _PNG for _, body in results)
    assert live[1] == wikimedia_gate.MEDIA_SLOTS


async def test_slots_come_back_after_errors_and_redirects() -> None:
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.path)
        if request.url.path == "/moved":
            return httpx.Response(302, headers={"location": _COMMONS_FILE})
        if request.url.path.endswith("gone.jpg"):
            return httpx.Response(404)
        return httpx.Response(200, content=_PNG, headers={"content-type": "image/png"})

    fetcher = _fetcher(handler)
    for _ in range(wikimedia_gate.MEDIA_SLOTS + 1):
        with pytest.raises(WebFetchError):
            await fetcher.fetch_bytes("https://upload.wikimedia.org/gone.jpg", as_image=True)
        await fetcher.fetch_bytes("https://upload.wikimedia.org/moved", as_image=True)
    # Every slot was handed back, so a fresh download still goes straight through.
    async with asyncio.timeout(1):
        await fetcher.fetch_bytes(_COMMONS_FILE, as_image=True)


async def test_a_wikipedia_429_is_final_and_skips_the_recovery_tiers() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "en.wikipedia.org":
            return httpx.Response(429, headers={"retry-after": "60"})
        return httpx.Response(200, content=b"# rendered", headers={"content-type": "text/markdown"})

    fetcher = WebFetcher(
        transport=httpx.MockTransport(handler), reader_url="http://reader:3000", wikimedia=_gate()
    )
    with pytest.raises(RateLimitedError) as err:
        await fetcher.fetch("https://en.wikipedia.org/wiki/Solar_tracker")
    assert err.value.status == 429
    assert hosts == ["en.wikipedia.org"]
    # The next page is refused from the bench, still with no request and no recovery.
    with pytest.raises(RateLimitedError):
        await fetcher.fetch("https://commons.wikimedia.org/wiki/File:Solar_trackers.jpg")
    assert hosts == ["en.wikipedia.org"]


def test_a_wikimedia_cooldown_never_lands_on_the_24h_skip_list() -> None:
    from jbrain.agent.webtools import _block_reason

    assert _block_reason(RateLimitedError("cooling", status=429)) is None
    assert _block_reason(WebFetchError("walled", status=429)) == "bot_blocked"


def test_the_user_agent_names_the_client_and_nobody_else() -> None:
    ua = wikimedia_gate.USER_AGENT
    assert ua.startswith("JBrain2/")
    assert "http" not in ua.replace("httpx/", "")
    assert "@" not in ua and "github" not in ua.lower()
