"""How many of the plan's Tavily credits are used this cycle, as Tavily itself counts them.

Brave's Settings line reads "542 of 1000" from a counter the box keeps, because Brave bills by
query. Tavily bills by CREDIT, and the cost of a call depends on its depth and how many pages it
extracts, so a box-side counter would drift from the bill. Tavily answers `GET /usage` with the
plan's own figures (owner, 2026-12-24: "start keeping track of tavily as well like we do for
brave"), so the Settings line shows exactly what the Tavily dashboard shows.

The read is cached for a few minutes per key: the Settings screen re-reads on every open, and
each read is a round trip to Tavily (it costs no credits). A failure is cached too, briefly, so
a dead key or a Tavily outage is not asked again on every render.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import structlog

log = structlog.get_logger()

# The Settings screen waits on the read, so it gets one deadline for the whole call, not
# httpx's per-phase timeouts (which a slow, trickling answer can stretch far past them).
_DEADLINE_S = 5.0
_TIMEOUT = httpx.Timeout(_DEADLINE_S, connect=2.0)
_FRESH_S = 300.0
_FAILED_S = 60.0


@dataclass(frozen=True)
class TavilyUsageReading:
    """The plan's credits used and allowed this billing cycle (`limit` None = unlimited), its
    name, the pay-as-you-go figures beside it, and when the box read them (ISO, UTC)."""

    used: int
    limit: int | None
    plan: str
    paygo_used: int
    paygo_limit: int | None
    read_at: str


def _int(value: object) -> int | None:
    # Documented as integers; a float (a fractional extract charge) is rounded, not refused.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return round(value)


def parse(body: object, read_at: str) -> TavilyUsageReading | None:
    """The reading from a `/usage` body: the account's plan figures, or the key's own when the
    account block is missing (a key scoped to a project). None when neither is there."""
    if not isinstance(body, dict):
        return None
    account = body.get("account")
    if isinstance(account, dict) and _int(account.get("plan_usage")) is not None:
        return TavilyUsageReading(
            used=_int(account.get("plan_usage")) or 0,
            limit=_int(account.get("plan_limit")),
            plan=str(account.get("current_plan") or ""),
            paygo_used=_int(account.get("paygo_usage")) or 0,
            paygo_limit=_int(account.get("paygo_limit")),
            read_at=read_at,
        )
    key = body.get("key")
    if isinstance(key, dict) and _int(key.get("usage")) is not None:
        return TavilyUsageReading(
            used=_int(key.get("usage")) or 0,
            limit=_int(key.get("limit")),
            plan="",
            paygo_used=0,
            paygo_limit=None,
            read_at=read_at,
        )
    return None


class TavilyUsage:
    """Reads `GET {base}/usage` with the effective key. One per process."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._clock = clock
        self._cache: dict[str, tuple[float, TavilyUsageReading | str]] = {}

    async def read(self, key: str) -> TavilyUsageReading | str:
        """The current reading, or a short reason it could not be read."""
        if not self._base_url or not key:
            return "no Tavily key"
        slot = hashlib.sha256(key.encode()).hexdigest()
        now = self._clock()
        cached = self._cache.get(slot)
        if cached is not None and now < cached[0]:
            return cached[1]
        result = await self._fetch(key)
        ttl = _FRESH_S if isinstance(result, TavilyUsageReading) else _FAILED_S
        # One key in practice; a replaced key's entry is dropped rather than kept forever.
        self._cache = {slot: (now + ttl, result)}
        return result

    async def _fetch(self, key: str) -> TavilyUsageReading | str:
        try:
            async with asyncio.timeout(_DEADLINE_S):
                async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
                    resp = await client.get(
                        f"{self._base_url}/usage", headers={"Authorization": f"Bearer {key}"}
                    )
        except TimeoutError:
            log.warning("web.tavily_usage_failed", error="deadline")
            return "Tavily did not answer in time"
        except httpx.HTTPError as exc:
            log.warning("web.tavily_usage_failed", error=type(exc).__name__)
            return "Tavily could not be reached"
        except ValueError:
            # A pasted key with a stray non-ASCII character cannot go in a header at all.
            return "the saved key has a character a header cannot carry; paste it again"
        if resp.status_code in (401, 403):
            return "Tavily rejected the API key"
        if resp.status_code == 429:
            return "Tavily is rate-limiting usage checks"
        if resp.status_code != 200:
            log.warning("web.tavily_usage_failed", status=resp.status_code)
            return f"Tavily returned HTTP {resp.status_code}"
        try:
            body = resp.json()
        except ValueError:
            return "Tavily's usage answer was not readable"
        reading = parse(body, datetime.now(tz=UTC).isoformat())
        return reading or "Tavily's usage answer was not readable"
