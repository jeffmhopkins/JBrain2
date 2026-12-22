"""Moving on from a host that rate-limits the box, for the tools that pull pictures and files.

Seen live 2026-12-19: hunting a sheepshead photo for a fishing video, jerv fetched one
Wikimedia Commons original after another, waited, and fetched again, through a run of 429s,
because Commons was the only place it knew to find image files and each new URL looked like
a fresh try to it. A 429 is the host saying "this box, not this file": the next file on the
same host fails the same way. So the first 429 in a turn marks the host, and the picture
tools refuse it for the rest of the turn with a pointer to another source. The memo is per
turn (`ToolContext.throttled_hosts`), so a reminder that retries later starts clean.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from jbrain.agent.loop import ToolContext
from jbrain.agent.url_provenance import site_of
from jbrain.web.fetch import WebFetchError

THROTTLED_STATUS = 429
REFUSAL_BRIEF = "skipped · host rate-limiting"


def _host(url: str) -> str:
    try:
        return (urlsplit(url.strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def site_label(url: str) -> str:
    """The site a URL is on, as the picture tools name it to the model."""
    return site_of(url) or _host(url) or "That site"


def _elsewhere(url: str) -> str:
    site = site_label(url)
    return (
        "Take the picture from a different site: another image_search result, or image_search"
        f' again with exclude_sites ["{site}"]. Do not wait and retry this host this turn.'
    )


def refusal(url: str, ctx: ToolContext) -> str | None:
    """The answer for a URL on a host that already rate-limited this turn, else None."""
    host = _host(url)
    if not host or host not in ctx.throttled_hosts:
        return None
    return f"Skipped: {host} is rate-limiting this box (HTTP 429 earlier this turn). " + _elsewhere(
        url
    )


def failure(url: str, exc: WebFetchError, ctx: ToolContext) -> str:
    """The tool's answer for a failed fetch, marking the host when it rate-limited us."""
    if exc.status != THROTTLED_STATUS:
        return str(exc)
    if host := _host(url):
        ctx.throttled_hosts.add(host)
    return f"{host or 'That site'} is rate-limiting this box (HTTP 429). " + _elsewhere(url)
