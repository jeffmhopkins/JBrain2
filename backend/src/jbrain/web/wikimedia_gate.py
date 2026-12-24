"""One box-wide budget for Wikimedia, shared by every agent and helper that fetches from it.

Seen live 2026-12-24: jerv fanned three image helpers out for a news page and all three went
to Commons at once, each with its own per-turn 429 memo (`agent/host_throttle.py`), so every
helper had to be refused by Wikimedia separately before it moved on, and each refusal set the
box back further. Wikimedia counts requests per client, not per helper: its robot policy
(wikitech.wikimedia.org/wiki/Robot_policy) asks for at most 2 concurrent media downloads from
upload.wikimedia.org, a few concurrent page reads, an honest User-Agent instead of a
browser one, and honoring Retry-After on a 429. So the fetcher keeps one gate for the whole
process: Wikimedia requests queue for a few shared slots, spaced apart, and the first 429
cools the host down for every caller until Retry-After passes, so a sibling helper is told
"rate-limited" at once instead of spending a request (and the box's standing) to learn it.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from email.utils import parsedate_to_datetime

import httpx

from jbrain import __version__

# Wikimedia's own projects; all of them sit behind the same edge and the same per-client limit.
_DOMAINS = (
    "wikimedia.org",
    "wikipedia.org",
    "wikidata.org",
    "wiktionary.org",
    "wikiquote.org",
    "wikisource.org",
    "wikibooks.org",
    "wikinews.org",
    "wikiversity.org",
    "wikivoyage.org",
    "mediawiki.org",
)
_MEDIA_HOST = "upload.wikimedia.org"

# The robot policy's ceilings: 2 concurrent media downloads; page reads kept to a few.
MEDIA_SLOTS = 2
PAGE_SLOTS = 3
# Gap between request starts on one lane: ~170 a minute, under the 200/min a compliant
# client gets, so a burst from several helpers never trips the limit by itself.
MIN_GAP_S = 0.35
# A 429 with no usable Retry-After still benches the lane this long (the policy's floor is 5s;
# a longer pause keeps a second wave of helpers from re-tripping it).
DEFAULT_COOLDOWN_S = 30.0
MAX_COOLDOWN_S = 900.0
# A cooldown this close to ending is waited out rather than refused.
WAIT_OUT_S = 5.0
# Longest a request queues for a slot before it is refused as busy.
QUEUE_TIMEOUT_S = 30.0
# A slot is held until its response is closed; this frees one whose caller never closed it.
SLOT_BACKSTOP_S = 330.0  # past fetch_file's 300 s deadline, so a live download keeps it

# An honest client name with no contact in it: a contact would name the owner to Wikimedia.
USER_AGENT = f"JBrain2/{__version__} httpx/{httpx.__version__}"


def _host(url: str) -> str:
    try:
        return (httpx.URL(url).host or "").lower().rstrip(".")
    except (httpx.InvalidURL, ValueError):
        return ""


def lane_for(url: str) -> str | None:
    """ "media" for Wikimedia's file host, "pages" for its other hosts, None for everyone else."""
    host = _host(url)
    if host == _MEDIA_HOST:
        return "media"
    if any(host == d or host.endswith("." + d) for d in _DOMAINS):
        return "pages"
    return None


def identified_headers(headers: dict[str, str]) -> dict[str, str]:
    """`headers` as Wikimedia asks a bot to send them: its own User-Agent, no browser costume."""
    out = {k: v for k, v in headers.items() if not k.lower().startswith("sec-fetch-")}
    out["User-Agent"] = USER_AGENT
    return out


def retry_after_s(value: str | None, *, now: float | None = None) -> float:
    """Seconds a Retry-After header asks for (delta-seconds or an HTTP date), clamped."""
    seconds = DEFAULT_COOLDOWN_S
    if value:
        value = value.strip()
        try:
            seconds = float(value)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(value).timestamp() - (now or time.time())
            except (TypeError, ValueError):
                seconds = DEFAULT_COOLDOWN_S
    if not math.isfinite(seconds):
        seconds = DEFAULT_COOLDOWN_S
    return min(max(seconds, WAIT_OUT_S), MAX_COOLDOWN_S)


def cooldown_message(seconds: float) -> str:
    return (
        f"Wikimedia is rate-limiting this box (HTTP 429) for about {seconds:.0f}s more. Take"
        " this from a different site; do not wait and retry Wikimedia this turn."
    )


class WikimediaBusy(Exception):
    """Wikimedia is cooling this box down (or every slot stayed full): don't send the request."""

    def __init__(self, message: str, *, throttled: bool) -> None:
        super().__init__(message)
        # True for a 429 cooldown (the caller reports HTTP 429), False for a full queue.
        self.throttled = throttled


class WikimediaGate:
    """The process-wide slots, spacing and 429 cooldown for Wikimedia requests."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._slots = {
            "media": asyncio.Semaphore(MEDIA_SLOTS),
            "pages": asyncio.Semaphore(PAGE_SLOTS),
        }
        self._spacing = {"media": asyncio.Lock(), "pages": asyncio.Lock()}
        self._next_start = {"media": 0.0, "pages": 0.0}
        self._cooled_until = {"media": 0.0, "pages": 0.0}

    def cooldown_left(self, lane: str) -> float:
        return max(0.0, self._cooled_until[lane] - self._clock())

    def rate_limited(self, lane: str, retry_after: str | None) -> float:
        """Bench `lane` for every caller after a 429; returns the seconds benched."""
        seconds = retry_after_s(retry_after)
        self._cooled_until[lane] = max(self._cooled_until[lane], self._clock() + seconds)
        return seconds

    async def _wait_out_cooldown(self, lane: str) -> None:
        left = self.cooldown_left(lane)
        if left > WAIT_OUT_S:
            raise WikimediaBusy(cooldown_message(left), throttled=True)
        if left > 0:
            await self._sleep(left)

    async def acquire(self, lane: str) -> Callable[[], None]:
        """Take one of `lane`'s slots after its turn in the spacing queue; returns the release,
        which is idempotent so a response's close and the backstop can both call it."""
        await self._wait_out_cooldown(lane)
        try:
            await asyncio.wait_for(self._slots[lane].acquire(), timeout=QUEUE_TIMEOUT_S)
        except TimeoutError:
            raise WikimediaBusy(
                "Wikimedia's request slots on this box stayed full; try another site",
                throttled=False,
            ) from None
        released = False

        def release() -> None:
            nonlocal released
            if not released:
                released = True
                self._slots[lane].release()

        try:
            async with self._spacing[lane]:
                gap = self._next_start[lane] - self._clock()
                if gap > 0:
                    await self._sleep(gap)
                self._next_start[lane] = self._clock() + MIN_GAP_S
            # A sibling may have been refused while this one queued.
            await self._wait_out_cooldown(lane)
        except BaseException:
            release()
            raise
        return release

    @asynccontextmanager
    async def slot(self, lane: str) -> AsyncIterator[None]:
        release = await self.acquire(lane)
        try:
            yield
        finally:
            release()
