"""The box's own public address, kept in `coder-egress`'s refusal list (CODER_SESSIONS_PLAN
§3 Egress).

NAT loopback would otherwise let a sandbox reach the owner's port-forwarded LAN services
through the box's public IP. Every 60 s the api asks Cloudflare's trace endpoint — through
`coder-egress` itself, the one URL Squid lets the api reach — and pushes the address to the
supervisor's fixed `coder.egress_acl`. Fail closed: when a lookup fails, or the address
changes, sandbox egress is first closed (`open: false`) and reopened only once the new
address is in the ACL; while the address is unknown no smoke (and, from C2, no session)
starts.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Awaitable, Callable
from typing import Final

import httpx

from jbrain import external_calls

log = logging.getLogger(__name__)

TRACE_URL: Final = "https://cloudflare.com/cdn-cgi/trace"
EGRESS_PROXY: Final = "http://coder-egress:3128"
INTERVAL_S: Final = 60.0
_TRACE_CAP: Final = 4096

Fetch = Callable[[], Awaitable[str]]
# (public_ips, open) -> None; raises on failure.
Push = Callable[[list[str], bool], Awaitable[None]]


def parse_trace(text: str) -> str | None:
    """The `ip=` line of a trace, if it is a single global address."""
    for line in text[:_TRACE_CAP].splitlines():
        if line.startswith("ip="):
            try:
                ip = ipaddress.ip_address(line[3:].strip())
            except ValueError:
                return None
            return str(ip) if ip.is_global else None
    return None


async def fetch_trace() -> str:
    # Untracked: a once-a-minute probe of the egress path, not use of an outside service.
    transport = external_calls.mark_untracked(httpx.AsyncHTTPTransport(proxy=EGRESS_PROXY))
    async with httpx.AsyncClient(transport=transport, timeout=10.0) as client:
        resp = await client.get(TRACE_URL)
        resp.raise_for_status()
        return resp.text


class PublicAddress:
    def __init__(self, push: Push, fetch: Fetch = fetch_trace) -> None:
        self._push = push
        self._fetch = fetch
        self._seen: str | None = None
        # Set only once the address is in the ACL and egress is open.
        self.ip: str | None = None

    @property
    def known(self) -> bool:
        return self.ip is not None

    async def _close(self, ips: list[str]) -> None:
        self.ip = None
        try:
            await self._push(ips, False)
        except Exception:  # noqa: BLE001 — retried next tick; unknown already refuses starts
            log.warning("coder egress close failed", exc_info=True)

    async def tick(self) -> None:
        try:
            ip = parse_trace(await self._fetch())
        except Exception:  # noqa: BLE001 — a failed lookup is an unknown address
            ip = None
        if ip is None:
            await self._close([self._seen] if self._seen else [])
            return
        if self._seen is not None and ip != self._seen:
            await self._close([self._seen, ip])
        self._seen = ip
        try:
            await self._push([ip], True)
        except Exception:  # noqa: BLE001 — not in the ACL, so not known
            log.warning("coder egress ACL push failed", exc_info=True)
            self.ip = None
            return
        self.ip = ip

    async def run(self, *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        while True:
            await self.tick()
            await sleep(INTERVAL_S)
