"""Fetch a URL and extract its readable text (docs/reference/ASSISTANT.md "Agent
selection").

This is the one genuinely outbound leg of the jerv sandbox: it GETs a
model-supplied URL and returns the page's main content as clean **markdown**
(headings, lists, emphasis, inline links, fenced code), PLUS the links the page
points at (resolved to absolute URLs) so the agent can navigate — follow a link, a
"next page", a file in a repository — by fetching one of them, not just read a
single page. It is bounded deliberately — only the jerv agent (no knowledge-base
access, no owner data in context) can reach it, the response and the link list are
size-capped, and extraction is on-box: trafilatura isolates the page's main content as
markdown (with the dependency-free HTML→markdown pass as the fallback for the title,
the navigation links, and any page trafilatura declines). A linked PDF is read for its
text layer (PyMuPDF) rather than refused; other binary content is refused. Non-HTML
text bodies pass through.

Two things keep the agent from routing a blocked URL through a third-party reader on
its own: the request presents as an ordinary browser (BROWSER_HEADERS), so a bot-wall
is far less likely to 403 it; and when a direct fetch IS blocked (403/429) or comes back
empty (a JS-rendered shell), an owner-configured reader endpoint (`reader_url`, an on-box
reader shipped with the stock stack by default) is used as a sanctioned fallback — the
target URL is the only thing that travels off-box, and it does so through a pinned
endpoint the owner controls rather than an unmonitored `r.jina.ai/<url>` the model built.
Empty `reader_url` disables the fallback. A definitive 404/410 is NOT retried through the
reader — the page does not exist, and the reader would only render the origin's soft
"no such page" stub (enough text to read as a successful fetch and hide the miss); the
real status rides back on `WebFetchError.status` so the model sees the 404 and corrects
the URL. A long page is returned in windows: `fetch(url, offset=…)` returns
`full_text[offset : offset+_MAX_CHARS]` alongside `FetchResult.total_chars`, so the tool
can page the model through the tail (the most recent rows of a long list) instead of
silently dropping it; `FetchResult.truncated` flags only the rarer case where the raw
download itself hit the byte cap, so even the full text is short of the real page.

SSRF guard: the URL is model-supplied, and api/worker share an internal Docker
network with Postgres, the embedder, SearXNG, and the MQTT auth endpoints — so a
fetch that resolved to a private/loopback/link-local/reserved address would be a
read primitive into the box's own services (and the cloud metadata endpoint). We
resolve the host first and refuse any such target, disable automatic redirects,
and re-validate every redirect hop's host the same way — so an allowlisted public
host cannot 30x its way to `db:5432` or `169.254.169.254`. The check alone is not the
guarantee — a name can answer public to it and private to the connect (DNS rebinding) — so
every direct client dials through `netguard`'s pinned transport, which re-resolves, refuses
any non-public answer and connects to the address it validated. The body is read as a
bounded stream, so an oversized response cannot be buffered whole into memory.
"""

from __future__ import annotations

import asyncio
import enum
import ipaddress
import json
import re
import socket
import time
import zlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast
from urllib.parse import urldefrag, urljoin, urlparse

import httpcore
import httpx
import structlog
from cachetools import TTLCache

from jbrain.htmltext import extract_page
from jbrain.web import wikimedia_gate
from jbrain.web.netguard import is_public_ip, pinned_transport
from jbrain.web.structured import embedded_data, gatsby_lines, gatsby_page_data_url, is_gatsby
from jbrain.web.tavily_health import TavilyHealth
from jbrain.web.wikimedia_gate import WikimediaGate

log = structlog.get_logger()

# A live provider of the Tavily tier's runtime state: `() -> (enabled, api_key)`, read fresh
# per fetch so the PWA Settings toggle + key take effect with no restart (the same "read
# app.settings live per call" seam the LLM router uses). Injected into `WebFetcher`; None
# disables the tier. Kept as a callable, not a session, so the fetcher stays DB-free.
TavilySettingsProvider = Callable[[], Awaitable[tuple[bool, str]]]
# The learned Tavily-first routing seam (docs/plans/TAVILY_FETCH_TIER_PLAN.md), kept as thin
# injected callbacks so the fetcher stays DB-free: `TavilyFirstHosts` reads the learned host set
# (domains byparr missed but Tavily recovered) so a listed host skips straight to Tavily;
# `RecordSolverFailed` marks such a domain when Tavily saves a fetch the on-box solver missed.
# Both best-effort (the backing repo fails open); None on either disables that half.
TavilyFirstHosts = Callable[[], Awaitable[frozenset[str]]]
RecordSolverFailed = Callable[[str], Awaitable[None]]


class _SolverOutcome(enum.Enum):
    """Why the on-box solver (byparr) tier returned what it did — so the learned Tavily-first
    routing can tell a GENUINE miss (byparr ran but couldn't clear the wall — worth recording so
    the domain routes Tavily-first) from an outage or an unconfigured solver (never the domain's
    fault, never recorded)."""

    UNCONFIGURED = "unconfigured"  # no solver_url — there is no byparr to have failed
    OUTAGE = "outage"  # byparr transport/HTTP error or a malformed body — transient, not the site
    MISS = "miss"  # byparr ran and returned a page, but it was still challenged / empty / a form
    OK = "ok"  # byparr recovered the page


_TIMEOUT = 20.0
# Tavily's Extract renders the page on THEIR cloud (advanced depth un-walls harder), so it is
# routinely slower than a plain GET — the shared 20s cap was aborting real extractions mid-render
# (observed live as `web.tavily_failed: ReadTimeout` on a page byparr had already failed). Give it
# its own headroom (below the solver's 70s, above the plain fetch).
_TAVILY_TIMEOUT = 45.0
# Repeat-extract cache. A deep-research fan re-opens the same walled URL across its gather/read/
# critique rounds; each repeat is another PAID Tavily call. A short in-process TTL cache collapses
# those repeats so one URL costs one credit per window — the exact pattern (and 60-min window) the
# SearXNG client already uses for repeat searches (jbrain.web.search). In-process + per-URL, which
# is adequate at personal scale (one API process).
_TAVILY_CACHE_TTL_S = 3600.0  # 60 min
_TAVILY_CACHE_MAX = 256  # LRU bound so the cache can't grow without limit
# The challenge solver drives a stealth browser that WAITS OUT a JS/managed challenge, so it
# is far slower than a plain fetch: `maxTimeout` is what the solver spends clearing the wall,
# and the HTTP timeout sits above it so we don't abort a solve that's about to succeed.
_SOLVER_MAX_TIMEOUT_MS = 60_000
_SOLVER_TIMEOUT = 70.0
# Cap the raw HTML download; a page beyond this is truncated (streamed, never buffered
# whole). Sized so a large reference page (a ~3 MB Wikipedia list article — HTML runs
# ~5-6 bytes per char of extracted text) downloads WHOLE, so the byte cap never starves
# extraction of the page tail; the extracted-text cap below is the intended binding one.
_MAX_BYTES = 5_000_000
# A larger cap for a binary image fetch (fetch_bytes) — a product photo is often a
# few MB, well over the text page cap, but still bounded so an endless/huge body can't
# be buffered whole. The decoded-pixel cap (agent.chat_images) is the memory bound;
# this bounds the encoded transfer.
_MAX_IMAGE_BYTES = 10_000_000
# The wall-clock bound on one `fetch_file` download. httpx's timeout is per read, so without
# it a server dripping a byte a second could hold a tool call for days.
_FILE_DEADLINE = 300.0
# Cap the extracted text handed to the model — one page window. ~30k chars ≈ ~8k tokens,
# a small enough slice that several fetches, history, and the model's own reasoning coexist
# in the agent window AND the local model's prompt-processing stays fast (a big window tanks
# throughput on the box as context grows). A long page is paged over via `offset`, and `find`
# jumps the window straight to a keyword so the model targets the right section instead of
# reading (or blindly guessing an offset into) the whole thing.
_MAX_CHARS = 30_000
_MAX_LINKS = 40  # cap the links surfaced for navigation; a link-heavy page is trimmed
_MAX_REDIRECTS = 4
_RATE_LIMITED = 429
# Cap the POST request body (a search/JSON API query). A model-built body is small; this
# bounds it so an accidental huge payload can't be shipped off-box in one call. The
# response is bounded by `_read_capped` (`_MAX_BYTES`) like the GET path.
_MAX_POST_BODY = 64 * 1024
# The content types a POST body may declare — a JSON payload or an HTML form encoding, the
# two shapes a search/JSON API endpoint expects. Nothing else (no multipart, no arbitrary
# type) so the POST path stays a narrow API-call primitive, not a general uploader.
POST_CONTENT_TYPES = frozenset({"application/json", "application/x-www-form-urlencoded"})
# When `find` lands the window on a keyword, start a little before the match so the model
# sees the lead-in (a table header, the sentence introducing the row), not a mid-line cut.
_FIND_LEAD = 200
# Cap the match-offset map surfaced for `find` — enough to navigate a clustered term without
# flooding the reply when a word appears hundreds of times; the full count is reported too.
_MAX_MATCH_OFFSETS = 20
# Cap the section outline (markdown headings + offsets) surfaced for a large page — enough to
# navigate a long article's structure without a heading line per row of a giant table.
_MAX_OUTLINE = 50
# Cap the matches surfaced in extract mode — enough to pull every date/price/id off a normal
# page without flooding the reply when a pattern hits a giant table; the true total is reported.
_MAX_EXTRACT_MATCHES = 100
# Chars of context surfaced on each side of an extracted match — enough to verify the hit (the
# label before a value, the sentence around a name) while keeping each match to one compact line.
_EXTRACT_CONTEXT = 60
# A markdown heading line: 1–6 '#', a space, the title (trailing '#'s tolerated). The extracted
# text is markdown (trafilatura / the fallback), so section headings are exactly these lines.
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(\S.*?)[ \t#]*$", re.MULTILINE)

# Present as an ordinary browser, not a bot. A bare custom User-Agent (and httpx's
# minimal default headers) is the single biggest reason a fetch comes back 403/429
# from bot-walled sites — which is what pushes the model to route the URL through a
# third-party reader instead. A realistic header set unblocks the common case; the
# fetch is still bounded by the SSRF guard, the size caps, and the jerv sandbox.
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    # Pinned to what `_read_capped` decodes: httpx's default would also offer br/zstd when
    # those packages happen to be installed, and the capped reader refuses them.
    "Accept-Encoding": "gzip, deflate",
}

# What a browser sends for an <img>, less the formats fetch_image can't keep (AVIF, SVG): a
# CDN that reads `Accept` would otherwise answer with one of those, and some hosts refuse an
# image request that asks for a web page first.
IMAGE_HEADERS = {
    **BROWSER_HEADERS,
    "Accept": "image/webp,image/png,image/jpeg,image/gif;q=0.9,*/*;q=0.5",
    "Sec-Fetch-Dest": "image",
    "Sec-Fetch-Mode": "no-cors",
    "Sec-Fetch-Site": "cross-site",
}

# A web page answering an image request is read only this far: enough for its <head>, where
# the preview picture is named, without pulling megabytes of script to refuse it.
_IMAGE_PAGE_BYTES = 1_000_000


@dataclass(frozen=True)
class FetchedFile:
    """A downloaded body as `fetch_file` read it. `truncated` means the cap cut it."""

    content_type: str
    body: bytes
    truncated: bool
    final_url: str
    disposition: str
    # The answering hop's status (always 2xx: an error status raises), for a caller's record.
    status: int = 200


class WebFetchError(RuntimeError):
    """A URL could not be fetched or read — a bad scheme, an unreachable host, a
    non-2xx response, or a non-text body. Surfaced as a recoverable tool error.

    `status` carries the upstream HTTP status when the failure was an HTTP error
    (else None), so a caller can tell a definitive 404/410 (the page is gone —
    don't launder it through the reader) apart from a bot-wall 403/429.

    `transient` marks a failure that is NOT the site's fault — a timeout, a DNS
    miss, a 5xx — so the domain-skip recorder never blocklists a host over a
    passing glitch. A PERSISTENT block (paywall, bot-wall, a 4xx that isn't 5xx)
    stays `transient=False`, the default, so it is the only kind worth recording."""

    def __init__(self, message: str, *, status: int | None = None, transient: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.transient = transient


class RateLimitedError(WebFetchError):
    """Wikimedia answered (or the box-wide gate already knows it would answer) 429, or the
    gate's slots stayed full (status None, transient). Final either way: the
    fetch ladder's recovery tiers re-fetch the same host from the box in a browser costume,
    which is what its bot filter refuses, and each try cost 25 to 70 s live (2026-12-24)."""


class HardBlockError(WebFetchError):
    """The site answered with a network-policy block aimed at automated readers (Reddit's
    "blocked by network security" page), not a challenge a browser can clear. Final for that
    URL: no reader/solver/Tavily recovery, no browse, and no 24h skip entry, since the same
    site's other pages often read fine (Reddit threads do while its search pages are blocked),
    and a skip would drop the whole site from web_search, which is the way around it."""


class SearchFormError(WebFetchError):
    """The fetched page is an interactive SEARCH FORM, not results — the query was never
    executed, so it is NOT evidence the record is absent. A distinct subclass so `fetch()`
    surfaces it WITHOUT the reader/solver recovery a bot-wall gets: a renderer cannot submit the
    form either, so escalation would be pure latency waste (`_is_search_form_page`)."""


# A definitive "this resource does not exist" — no reader fallback (the reader would
# only render the origin's soft "no such page" stub, which has enough text to read as
# a successful fetch and hide the miss). A bot-wall (403/429) or transient error still
# gets the reader, which can render past it.
_GONE_STATUSES = frozenset({404, 410})


def _fetch_error_message(status: int | None) -> str:
    """The recoverable-error text handed to the model. A 404/410 says the page is
    gone and nudges the model to verify/search rather than re-fetch a guessed URL."""
    if status in _GONE_STATUSES:
        return (
            f"that URL could not be fetched (HTTP {status}) — the page does not exist. "
            "Verify the URL or web_search for the right one; do not guess a URL variant."
        )
    if status is not None:
        return f"that URL could not be fetched right now (HTTP {status})"
    return "that URL could not be fetched right now"


# --- Bot-challenge / anti-bot interstitial detection -------------------------
# A Cloudflare/DataDome/Imperva/etc. wall often answers 200 with a CHALLENGE page
# ("Just a moment…", "Update Browser Required", "enable JavaScript and cookies") instead
# of the article — served directly, or (the common case here) laundered through the
# reader, which renders the challenge in a real browser and hands its markdown back as a
# clean 200. Without this the pipeline ingested that junk as content and CITED it — the
# "Update Browser Required" floridapolitics.com miss the reader turned into a fake source.
# Detection makes a blocked page an honest failure: the direct path raises (status left
# None, so the reader is still tried exactly as for a 403), the reader path returns None
# (so `fetch` surfaces the original block), and neither ever becomes a WebSource.
#
# Precision over recall — a false positive DROPS A REAL ARTICLE, so the bar is "never flag
# legitimate prose". Tier 1 markers (title/body strings that don't occur in real content)
# fire at any length; every weaker marker is gated on a SHORT page (a challenge page is
# tens of words, an article is hundreds) and/or a co-occurring combo, so an article that
# merely mentions Cloudflare is not flagged. Signatures from FlareSolverr, microlinkhq's
# is-antibot, and current Cloudflare/DataDome/Imperva/Akamai/PerimeterX challenge markup.
_CHALLENGE_TITLE_MARKERS = (
    "just a moment",
    "attention required! | cloudflare",
    "access to this page has been denied",
    "update browser required",
)
_CHALLENGE_BODY_MARKERS = (  # canonical phrases — never in real prose, so length-independent
    "enable javascript and cookies to continue",
    "needs to review the security of your connection before proceeding",
    "checking your browser before accessing",
    "request unsuccessful. incapsula incident id",
    "access to this page has been denied because we believe you are using automation tools",
    "please enable js and disable any ad blocker",
    "press & hold to confirm you are a human",
    "verify you are human by completing the action below",
    # Google's reCAPTCHA "sorry" / unusual-traffic interstitial — what the (now-defunct)
    # `webcache.googleusercontent.com` fallback and a rate-limited Google property return in
    # place of content. Its ~150-word body cleared the weak-marker length gate below, so it
    # was slipping through and getting cited as a source (deep-research news runs). These are
    # Google's exact strings, never in an article.
    "our systems have detected unusual traffic from your computer network",
    "this page appears when google automatically detects requests coming from your computer",
)
_CHALLENGE_SHORT_WORDS = 200  # a challenge page is tiny; a real article clears this easily
_CHALLENGE_TINY_WORDS = 60

# A recovery tier (reader/solver) that renders fewer than this many chars of extracted text
# has not really recovered the page — it handed back a near-empty shell (a blocked origin the
# reader rendered as just its title, e.g. "reuters.com\n=====", ~27 chars). Such a result must
# NOT short-circuit escalation: the heavier solver still deserves a try. A real article clears
# this by orders of magnitude, so the bar is deliberately low (measured on the FULL extracted
# text, so a big page with a non-matching `find` window is never mistaken for a shell).
_MIN_RECOVERED_CHARS = 200
# The same bar, public: a fetch whose WHOLE page is under it reads as thin to the browse
# tool's fetch-first gate (agent/browse_gate.py).
THIN_PAGE_CHARS = _MIN_RECOVERED_CHARS
_CHALLENGE_SHORT_MARKERS = (  # specific, but gated to a short page for false-positive safety
    "update browser required",
    "sorry, you have been blocked",
    "please turn javascript on and reload the page",
    "captcha-delivery.com",
    "checking if the site connection is secure",
)
_CHALLENGE_WEAK_MARKERS = (  # risky single words — counted only on a near-empty page
    "cloudflare",
    "captcha",
    "ddos-guard",
    "incapsula",
    "datadome",
)


# A network-policy block page: the site has refused automated readers outright and asks scripts
# to register for its API. Distinct from a challenge (which the solver exists to clear): a hard
# block is final, so it raises HardBlockError from whichever tier sees it. Reddit serves one on
# www search pages and old.reddit; its thread pages read fine (2026-12-26 live check).
_HARD_BLOCK_MARKERS = (
    "you've been blocked by network security",
    "whoa there, pardner",
    "your request has been blocked due to a network policy",
)


def _is_hard_block_page(text: str) -> bool:
    """Whether extracted text is a network-policy block page. Gated on a short page, like the
    weaker challenge markers, so a thread that quotes the phrase is never dropped."""
    if len(text.split()) >= _CHALLENGE_SHORT_WORDS:
        return False
    b = text.lower().replace("\u2019", "'")
    return any(m in b for m in _HARD_BLOCK_MARKERS)


def _hard_block_error(url: str, via: str) -> HardBlockError:
    log.warning("web.hard_blocked", url=url, via=via)
    msg = (
        "that site blocks automated readers on this page (a network-policy block, not a"
        " challenge a browser can clear). This is final: do not browse it or fetch another"
        " address for the same page."
    )
    host = (urlparse(url).hostname or "").lower()
    if host == "reddit.com" or host.endswith(".reddit.com"):
        msg += (
            " Reddit blocks its own search pages and old.reddit, but its thread pages read:"
            " web_search the topic with sites reddit.com, then web_fetch a"
            " www.reddit.com/r/<sub>/comments/... link from the results."
        )
    else:
        msg += " web_search for another source or another copy of it."
    return HardBlockError(msg, transient=False)


# Reddit sends its block page as a 403 (a 429 for old.reddit's rate wall), so the direct tier
# reads the body of those before raising. Without that, a box whose reader and solver both miss
# surfaces a bare 403, which lands the site on the 24h skip list and opens browse.
_BLOCK_PAGE_STATUSES = frozenset({403, 429})
_BLOCK_PAGE_BYTES = 64_000


async def _raise_if_hard_block(resp: httpx.Response, url: str) -> None:
    """Raise HardBlockError when an error response's body is a network-policy block page."""
    if "html" not in resp.headers.get("content-type", "").lower():
        return
    # A body that won't read or decode only loses the peek: the caller still raises the 403/429.
    try:
        body, _ = await _read_capped(resp, max_bytes=_BLOCK_PAGE_BYTES)
        html = body.decode(_charset(resp.headers.get("content-type", "")) or "utf-8", "replace")
    except (httpx.HTTPError, WebFetchError, LookupError, ValueError):
        return
    _title, text, _hrefs = _extract_html(html, base=url)
    if _is_hard_block_page(text):
        raise _hard_block_error(url, "direct")


def _is_challenge_page(title: str, text: str) -> bool:
    """Whether (title, extracted text) is a bot-challenge interstitial rather than real
    content — see the block comment above for the seams that act on a True verdict and why
    this is tuned hard for precision. Tier 1 fires on canonical title/body strings at any
    length; Tier 2 on a short page with a specific marker or a combo; Tier 3 on a near-empty
    page dominated by a single weak marker."""
    t = title.strip().lower()
    b = text.lower()
    if any(m in t for m in _CHALLENGE_TITLE_MARKERS):
        return True
    if any(m in b for m in _CHALLENGE_BODY_MARKERS):
        return True
    words = len(text.split())
    if words < _CHALLENGE_SHORT_WORDS:
        if any(m in b for m in _CHALLENGE_SHORT_MARKERS):
            return True
        if (
            ("access denied" in b and "don't have permission to access" in b and "reference #" in b)
            or ("cloudflare" in b and "ray id" in b and ("blocked" in b or "unable to access" in b))
            or ("you have been blocked" in b and "why did this happen" in b)
            or ("verifying you are human" in b and "few seconds" in b)
            # The AMS's wall: a ~100-word page titled "Verifying your connection" that read as
            # a successful fetch, so the source was quietly dropped. Title and body both, as
            # the phrase alone is ordinary English on a VPN or router help page.
            or ("verifying your connection" in t and "verifying your connection" in b)
            or ("verify you are a human" in b and ("perimeterx" in b or "px-captcha" in b))
        ):
            return True
    return words < _CHALLENGE_TINY_WORDS and any(m in b for m in _CHALLENGE_WEAK_MARKERS)


# --- JS-app shell detection (a page whose content is painted by scripts) ------
# A single-page app serves a near-empty HTML skeleton and paints the article from
# JavaScript, so the static extractor sees nothing — or only the scraps of chrome that
# survived stripping (a cookie line, a "Loading…" placeholder, a splash-screen script's
# stray text). Escalation used to fire ONLY on a strictly EMPTY extraction, while every
# recovery tier has to clear `_MIN_RECOVERED_CHARS` to win: the direct tier alone won at a
# single character. So a shell that leaked a few words short-circuited the whole ladder and
# came back as a successful fetch of an apparently empty page, which reads to the model as
# "this page has nothing on it" rather than "we never rendered it" (observed on
# `qwen.ai/blog`: 92 KB of HTML, 53 `<script>` tags, zero extracted text).
#
# Detection is EVIDENCE-based, not merely "the text was short", because the two mistakes
# cost differently. Missing a shell wastes nothing but a page we already failed to read;
# flagging a genuinely short real page (a three-line status notice) burns the heavy solver
# and the PAID Tavily tier on every fetch of it. Two independent signals, either sufficient:
# the classic SPA hydration markers, and the shape that catches a framework we don't know —
# a lot of HTML and a lot of `<script>`, with almost no readable text to show for it. Both
# are gated on a thin extraction, so a real article never reaches the marker check at all.
_JS_APP_MARKERS = (
    "__next_data__",
    "__nuxt__",
    "window.__initial_state__",
    "window.__initial_data__",
    "window.__remix_context__",
    'id="root"',
    "id='root'",
    'id="__next"',
    'id="app"',
    "data-reactroot",
    "data-server-rendered",
    "ng-app",
)
# A `<noscript>` telling the reader to switch JavaScript on is the site saying outright that
# the content needs a browser. Bounded so a giant noscript block can't drive a slow scan.
_JS_APP_NOSCRIPT_RE = re.compile(
    r"<noscript[^>]*>.{0,600}?(?:enable|turn on|activate|requires?)\s+javascript",
    re.IGNORECASE | re.DOTALL,
)
_SCRIPT_TAG_RE = re.compile(r"<script\b", re.IGNORECASE)
# The unknown-framework shape: this much HTML and this many script tags, yet a thin
# extraction. Sized well above a hand-written page that merely loads analytics.
_JS_APP_MIN_HTML = 20_000
_JS_APP_MIN_SCRIPTS = 8


def _looks_like_js_app(html: str, text: str) -> bool:
    """Whether `html` is a JS app's un-rendered shell rather than a page whose content is
    genuinely short — the signal that makes a thin extraction worth escalating to a
    renderer. See the block comment above for the two signals and why this is gated on a
    thin extraction rather than tuned on text length alone. A no-op without raw HTML (the
    reader path has markdown only)."""
    if not html or len(text.strip()) >= _MIN_RECOVERED_CHARS:
        return False
    lower = html.lower()
    if any(marker in lower for marker in _JS_APP_MARKERS):
        return True
    if _JS_APP_NOSCRIPT_RE.search(lower):
        return True
    return len(html) >= _JS_APP_MIN_HTML and len(_SCRIPT_TAG_RE.findall(lower)) >= (
        _JS_APP_MIN_SCRIPTS
    )


# What a model is told when a fetch came back as an un-rendered shell (`FetchResult.js_shell`). It
# lives here, beside the detector and next to `_SEARCH_FORM_MESSAGE`, because BOTH of jerv's fetch
# paths in `agent/webtools.py` need it, and two copies of a message this specific would drift. Two
# jobs, both learned from watching a real miss: say WHY the page looks empty, so "no readable text"
# isn't read as "this topic has no page"; and say what the fetcher ALREADY tried (the whole direct →
# reader → solver → Tavily ladder ran before this message existed), so the next call goes to another
# source instead of re-fetching the same URL in the hope of shaking content loose.
JS_SHELL_MESSAGE = (
    "That page ({url}) is a JavaScript app: its HTML carries no readable content — the text is"
    " painted by scripts in a browser. It was already retried through a headless renderer and a"
    " stealth browser, which recovered nothing either, so re-fetching this URL (with any offset,"
    " find, or method) will not help. Get the same material another way: search for it on a site"
    " that serves real HTML (a write-up, a mirror, the project's docs, repository, or arXiv"
    " page), or fetch a data endpoint if you have its URL (an RSS feed, or the JSON API the page"
    " itself calls). This is NOT evidence that the page is empty or that the topic doesn't exist."
)


# --- Location / store gate detection -----------------------------------------
# A cinema or retail chain that keeps "which theater/store" in browser storage serves every
# visitor without one the same template: a page that reads "Please select a location" and
# nothing else (Epic Theatres, 2026-10-04: 221 characters on direct fetch, reader and solver
# alike). It cleared `_MIN_RECOVERED_CHARS`, so it came back as a successful fetch of a page
# with nothing on it, and jerv spent 48 steps on aggregators. Length cannot tell this page
# from a genuinely short one — the WORDING can. A gate is flagged, never escalated: every
# recovery tier renders the same template, because the choice lives in the visitor's browser,
# not behind a wall. What helps is a browser that makes the choice (`browse`).
_GATE_MARKERS = (
    "select a location",
    "select your location",
    "choose a location",
    "choose your location",
    "set your location",
    "select a theater",
    "select a theatre",
    "select your theater",
    "select your theatre",
    "choose a theater",
    "choose a theatre",
    "choose your theater",
    "choose your theatre",
    "select a cinema",
    "choose your cinema",
    "select a store",
    "select your store",
    "choose a store",
    "choose your store",
    "set your store",
    "find your store",
    "select your preferred",
    "enter your zip",
    "enter a zip",
    "enter your postal code",
)
# A gate page is a template; a real page that merely MENTIONS "select your store" in its
# header has thousands of characters of content around it.
_GATE_MAX_CHARS = 1_500


def looks_like_location_gate(title: str, text: str) -> bool:
    """Whether a page is a location/store picker standing in for the content, rather than a
    short page that happens to say so (see the block comment above)."""
    if len(text.strip()) > _GATE_MAX_CHARS:
        return False
    lower = f"{title}\n{text}".lower()
    return any(marker in lower for marker in _GATE_MARKERS)


# What jerv's `web_fetch` appends to a gated page. Kept beside the detector like the JS-shell
# message; the `browse` suggestion is added by the tool only for a caller that holds it.
LOCATION_GATE_NOTE = (
    "[Note: this page is a location/store picker, not the content — the site shows nothing"
    " until a visitor chooses a theater, store or area, and it keeps that choice in the"
    " browser. Re-fetching it, through any reader, returns the same template. This is NOT"
    " evidence the information is missing.]"
)
# The same warning for the more dangerous half — a shell that leaked a few words of chrome. It
# LOOKS like a successful (if short) read, so without the note the model quotes page furniture
# as if it were the article.
JS_SHELL_NOTE = (
    "[Note: this URL is a JavaScript app and the text above is only the shell that survived —"
    " the renderer and stealth browser were already tried and recovered no more. Treat this as an"
    " UNREAD page, not a short one: find the same material on a site that serves real HTML rather"
    " than re-fetching this URL.]"
)


# --- Paywall / subscriber-wall detection -------------------------------------
# A metered/subscriber site often answers 200 with a SHORT wall in place of the article
# ("Subscribe to continue reading"), which the extractor pulls as the page's "content" —
# a fetch that reads as a success but carries no readable article. Detecting it makes that
# an honest block (`_fetch_direct` raises, the handler records the domain for the 24h skip)
# instead of a fake cited source.
#
# Precision over recall, exactly like `_is_challenge_page`: a false positive DROPS A REAL
# ARTICLE, so every marker is a CANONICAL wall phrase AND the verdict is gated on a SHORT
# body — a long article that merely mentions "subscribe" (a newsletter CTA at the foot of
# real prose) must never match.
_PAYWALL_MARKERS = (
    "subscribe to continue reading",
    "this content is for subscribers",
    "to continue reading, subscribe",
    "already a subscriber",
    "create a free account to keep reading",
    "subscribers only",
)
_PAYWALL_SHORT_WORDS = 200  # a bare wall is a sentence or two; a real article clears this easily


def _is_paywall_page(title: str, text: str) -> bool:
    """Whether (title, extracted text) is a paywall/subscriber wall rather than the article —
    a SHORT body carrying a canonical subscribe-wall phrase. Gated on length (like
    `_is_challenge_page`) so a full article that mentions "subscribe" in passing is never
    flagged, keeping the precision bar that a false positive would drop a real page."""
    if len(text.split()) >= _PAYWALL_SHORT_WORDS:
        return False
    b = text.lower()
    return any(m in b for m in _PAYWALL_MARKERS)


# --- "Search form, not results" detection (honest degradation for un-queryable portals) ------
# A dynamic government portal (FL Sunbiz `CorporationSearch/ByName`, FL DFS DICE `pb_*.asp`)
# answers a bare GET with its empty SEARCH FORM, not results — `web_fetch` can't run the form's
# client-side / POST query. Ingested as content, that empty form read as "no record found" — the
# exact laundering that let a candidate profile assert "no entity" when the search never ran.
# On a True verdict `_fetch_direct` raises `SearchFormError`, which `fetch()` surfaces WITHOUT
# the reader/solver recovery a bot-wall gets: a renderer cannot submit the form either, so
# escalation would be pure latency waste (a search form IS the served content, not a wall to
# render past).
#
# Precision over recall — a false positive DROPS A REAL PAGE — so this fires ONLY when the main
# content genuinely IS a search form: a SHORT extracted body (the form labels + boilerplate, not
# an article) that carries a query input + a submit control in the raw HTML, AND shows no sign
# the query actually ran (no result-bearing table in the raw HTML, no "results"/"no results"
# text). A nav search box on a real article, or a genuine (even empty) results page, is not
# flagged. The detector needs the RAW HTML; on the reader path (markdown only) it is a no-op, so
# form detection relies on the direct path (where the un-queried portal form is served).
_FORM_SHORT_WORDS = 200  # a bare form is form labels + boilerplate; a real article clears this
_RESULTS_PRESENT_MARKERS = (  # the query DID run (even to empty) — a real results page, not a form
    "no results",
    "no records found",
    "no record found",
    "no matching records",
    "0 results",
    "did not match",
    "your search returned",
    "results found",
    "showing results",
    "search results for",
)
_TR_RE = re.compile(r"<tr\b.*?</tr>", re.IGNORECASE | re.DOTALL)


def _has_search_form(h: str) -> bool:
    """Whether the raw HTML's main interactive element is a search form — a `<form>` carrying a
    free-text query field (or a select/textarea) AND a submit control. Deliberately structural
    (not phrase-based) so it generalizes across portals."""
    if "<form" not in h:
        return False
    has_query_field = (
        'type="text"' in h
        or "type='text'" in h
        or 'type="search"' in h
        or "type='search'" in h
        or "<select" in h
        or "<textarea" in h
    )
    has_submit = (
        'type="submit"' in h
        or "type='submit'" in h
        or "<button" in h
        or 'value="search"' in h
        or "value='search'" in h
    )
    return has_query_field and has_submit


def _has_result_rows(h: str) -> bool:
    """A result-bearing table in the RAW HTML — ≥2 rows each carrying a data cell with a link (a
    results list linking to detail pages, the shape a portal's SearchResults page has). A bare
    form, or a layout table with no linked data rows, does not trip it — so a real (even empty)
    results page whose rows the extractor dropped is never mistaken for an unexecuted form."""
    linked = sum(1 for r in _TR_RE.findall(h) if "<td" in r.lower() and "<a " in r.lower())
    return linked >= 2


def _is_search_form_page(title: str, text: str, html: str) -> bool:
    """Whether (title, extracted text, raw HTML) is an un-queried search FORM rather than
    content or results — see the block comment above for the seams and the precision bar. False
    whenever the raw HTML is unavailable (the reader's markdown path), so detection rides the
    direct path where the portal serves the form."""
    if not html:
        return False
    b = text.lower()
    if any(m in b for m in _RESULTS_PRESENT_MARKERS):
        return False  # the query ran (even to empty) — a real results page, not a bare form
    if len(text.split()) >= _FORM_SHORT_WORDS:
        return False  # a content-rich page with an incidental search box — never flag prose
    if _has_result_rows(html):
        return False  # results present in the raw HTML even if the extractor dropped them
    return _has_search_form(html)


# The distinct, model-visible observation for a True verdict — NOT the form text and NOT a bare
# "no readable text": the query was never executed, so this is not evidence of absence.
_SEARCH_FORM_MESSAGE = (
    "that URL is an interactive search FORM, not results — the query was not executed, so this "
    "is NOT evidence the record does not exist. Find the portal's result/detail URL (the page "
    "its search leads to), a cached copy, or an official index/record page, or web_search for "
    "the specific record; do not read this as 'no record found'."
)


@dataclass(frozen=True)
class FetchResult:
    url: str
    title: str
    text: str
    # The page's outbound links, resolved to absolute http(s) URLs, deduped and
    # capped — what lets the agent navigate (fetch one to follow it) instead of being
    # stuck on a single page. Empty for a non-HTML body.
    links: tuple[str, ...] = ()
    # True when even the FULL extracted text is itself incomplete because the raw body hit
    # `_MAX_BYTES` — the page was too large to download whole, so pagination cannot reach
    # past it. (Clipping to `_MAX_CHARS` is NOT this: that tail is recoverable via `offset`.)
    truncated: bool = False
    # Pagination over the extracted text. `text` is the window `full[offset : offset+_MAX_CHARS]`;
    # `offset` is where this window starts and `total_chars` is the length of the FULL extracted
    # text. The tool compares `offset + len(text)` against `total_chars` to tell the model whether
    # more remains and, if so, the next `offset` to pass — so a long list's tail is fetchable, not
    # just flagged as dropped.
    offset: int = 0
    total_chars: int = 0
    # Keyword locate (`find`): when the caller passes a term, the window is positioned at the first
    # occurrence at/after the requested offset so the model reads the right SECTION of a big page
    # instead of guessing an offset. `match_offsets` is the (capped) list of match positions from
    # there on and `match_count` the true total — the tool surfaces them so the model can jump to a
    # specific later hit with `offset=`. `find_term` echoes the query for the reply text.
    find_term: str = ""
    match_offsets: tuple[int, ...] = ()
    match_count: int = 0
    # Section outline of the FULL page: (offset, heading level, title) per markdown heading,
    # capped at `_MAX_OUTLINE`, with `outline_count` the true total. The tool surfaces it on a
    # big page so the model can jump straight to a section by `offset` instead of paging blindly.
    outline: tuple[tuple[int, int, str], ...] = ()
    outline_count: int = 0
    # The WHOLE extracted text (not just the `text` window) — what a caller persists so a
    # long page/transcript can be re-read and paged across turns without a network re-fetch
    # (docs/plans/CROSS_TURN_TOOL_RESULTS_PLAN.md). Empty on a result built without it.
    full_text: str = ""
    # Which leg of the direct → reader → solver → tavily ladder actually produced this text.
    # Escalation is invisible from the outside — a page recovered by the stealth browser is
    # shaped exactly like one the plain GET served — so without this, diagnosing a fetch means
    # correlating structured logs by hand. The owner runs this box from a phone with no
    # terminal (CLAUDE.md #10), so "which tier served?" has to be answerable from the reply
    # itself. Reported by `POST /api/debug/fetch`; the agent never sees it.
    tier: str = ""
    # True when this text is a JavaScript app's un-rendered shell (`_looks_like_js_app`) that
    # NO tier managed to paint — the page is real, we just never saw it. Set only on a result
    # `fetch` is about to hand back, so it means "what you are holding is the shell", and the
    # tool can say the URL needs a browser we already tried instead of the ambiguous "no
    # readable text", which the model reads as "the page is empty".
    js_shell: bool = False
    # True when the first page is a location/store picker standing in for the content
    # (`looks_like_location_gate`) — a "successful" fetch of a page with nothing on it.
    gated: bool = False
    # The page's embedded structured data (JSON-LD, microdata, hydration state, Gatsby
    # page-data) flattened to capped `path: value` lines (`web.structured`), "" for none. Read
    # from the served HTML, so a JS shell's data still reaches the reader without a browser.
    structured: str = ""


def _find_offsets(
    text: str, needle: str, *, at_least: int, find_regex: bool = False
) -> tuple[tuple[int, ...], int]:
    """Character offsets of `needle` in `text` at/after `at_least`, as (capped_list,
    total_count). Case-insensitive. `find_regex` treats `needle` as a regular expression
    (the caller validates it compiles first); otherwise it is a literal substring. Both scan
    non-overlapping; the capped list bounds the match-map tokens while `total_count` still
    reports the true number of hits."""
    offsets: list[int] = []
    total = 0
    if find_regex:
        try:
            pattern = re.compile(needle, re.IGNORECASE)
        except re.error:
            return (), 0  # a bad pattern is caught+reported by the tool; defensive here
        for m in pattern.finditer(text, at_least):
            if m.start() == m.end():
                continue  # skip zero-width matches (e.g. `a*`) so they don't flood the map
            total += 1
            if len(offsets) < _MAX_MATCH_OFFSETS:
                offsets.append(m.start())
        return tuple(offsets), total
    hay = text.lower()
    pin = needle.lower()
    step = max(1, len(pin))
    i = hay.find(pin, at_least)
    while i != -1:
        total += 1
        if len(offsets) < _MAX_MATCH_OFFSETS:
            offsets.append(i)
        i = hay.find(pin, i + step)
    return tuple(offsets), total


@dataclass(frozen=True)
class ExtractMatch:
    """One regex match from extract mode: the matched span, its capture groups (empty when the
    pattern has none — a None group becomes ""), the character offset in the FULL extracted text
    (so the model can `offset` there to read around it), and a whitespace-collapsed context
    window around it so the model can verify the hit without re-reading the page."""

    match: str
    groups: tuple[str, ...]
    offset: int
    context: str


def extract_matches(
    text: str,
    pattern: str,
    *,
    max_matches: int = _MAX_EXTRACT_MATCHES,
    context: int = _EXTRACT_CONTEXT,
) -> tuple[tuple[ExtractMatch, ...], int]:
    """Every case-insensitive match of `pattern` in `text` as (capped_list, true_total) — the
    engine behind extract mode. The caller validates the pattern compiles; a bad pattern here
    defensively yields no matches. Zero-width matches are skipped so a pattern like `a*` can't
    flood the list. Each match carries its capture groups (so a grouped pattern extracts FIELDS,
    not just the whole span — e.g. the number out of `Price: \\$(\\d+)`) and a collapsed context
    snippet; the capped list bounds the reply while `true_total` still reports every occurrence."""
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return (), 0
    out: list[ExtractMatch] = []
    total = 0
    for m in compiled.finditer(text):
        if m.start() == m.end():
            continue  # skip zero-width matches so `a*`/`(?=x)` can't flood the list
        total += 1
        if len(out) < max_matches:
            lo = max(0, m.start() - context)
            hi = min(len(text), m.end() + context)
            out.append(
                ExtractMatch(
                    match=m.group(0),
                    groups=tuple(g if g is not None else "" for g in m.groups()),
                    offset=m.start(),
                    context=" ".join(text[lo:hi].split()),
                )
            )
    return tuple(out), total


def _outline(text: str) -> tuple[tuple[tuple[int, int, str], ...], int]:
    """The page's section outline as ((offset, level, title), …), capped, plus the true total.
    Each markdown heading in the FULL text becomes one entry whose offset the model can pass as
    `offset` to jump to that section — a table of contents for a page too big for one window."""
    entries: list[tuple[int, int, str]] = []
    total = 0
    for m in _HEADING_RE.finditer(text):
        total += 1
        if len(entries) < _MAX_OUTLINE:
            entries.append((m.start(), len(m.group(1)), m.group(2).strip()))
    return tuple(entries), total


def _window_and_find(
    text: str,
    *,
    url: str,
    title: str,
    links: tuple[str, ...],
    offset: int,
    find: str,
    find_regex: bool = False,
    body_truncated: bool,
    tier: str,
    window: int = _MAX_CHARS,
) -> FetchResult:
    """Build the FetchResult: window `text` at `offset` (pagination) and, when `find` is
    given, re-anchor the window on the first keyword match at/after `offset` (so the model
    lands on the right SECTION, not a guessed offset) and attach the match map + section
    outline. `find_regex` matches `find` as a regular expression. Shared by the direct and
    reader paths so both page and locate identically. `window` sizes one page of text: a
    web page gets `_MAX_CHARS`, and a caller reading something smaller (an email body)
    passes its own, so a single read can't spend a page-sized budget on one message."""
    match_offsets: tuple[int, ...] = ()
    match_count = 0
    start = offset
    if find:
        match_offsets, match_count = _find_offsets(
            text, find, at_least=offset, find_regex=find_regex
        )
        if match_offsets:
            start = max(0, match_offsets[0] - _FIND_LEAD)
    outline, outline_count = _outline(text)
    return FetchResult(
        url=url,
        title=title,
        text=text[start : start + max(1, window)],
        links=links,
        truncated=body_truncated,
        offset=start,
        total_chars=len(text),
        find_term=find,
        match_offsets=match_offsets,
        match_count=match_count,
        outline=outline,
        outline_count=outline_count,
        full_text=text,
        tier=tier,
    )


def window_text(
    text: str,
    *,
    url: str,
    title: str,
    offset: int = 0,
    find: str = "",
    find_regex: bool = False,
    tier: str = "youtube",
    window: int = _MAX_CHARS,
) -> FetchResult:
    """Wrap ready-made text (not fetched HTML — e.g. a composed YouTube view, an email body)
    in a FetchResult with the SAME offset/find windowing a fetched page gets, so the tool pages
    and keyword-jumps it identically. `truncated` is False: the caller already holds the whole
    text. `window` sizes one page, for a caller whose text is smaller than a web page."""
    return _window_and_find(
        text,
        url=url,
        title=title,
        links=(),
        offset=max(0, offset),
        find=find,
        find_regex=find_regex,
        body_truncated=False,
        tier=tier,
        window=window,
    )


_YOUTUBE_HOSTS = frozenset(
    {"youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com", "youtu.be"}
)


def is_youtube_url(url: str) -> bool:
    """Whether `url` is a YouTube watch/short/share link — the pages web_fetch reads as a
    lightweight title+channel+description+captions view instead of scraping the JS shell."""
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.") in _YOUTUBE_HOSTS


def _collect_links(hrefs: list[str], *, base: str) -> tuple[str, ...]:
    """Resolve raw hrefs against the page's final URL into absolute http(s) links,
    dropping fragments, non-http(s) schemes (mailto:, javascript:, …), the page's own
    URL, and duplicates — order preserved, capped at `_MAX_LINKS`. This is what turns
    a single fetch into navigable browsing without a headless browser."""
    base_clean = urldefrag(base)[0]
    seen: set[str] = set()
    out: list[str] = []
    for href in hrefs:
        absolute = urldefrag(urljoin(base, href.strip()))[0]
        if urlparse(absolute).scheme not in ("http", "https"):
            continue
        if absolute == base_clean or absolute in seen:
            continue
        seen.add(absolute)
        out.append(absolute)
        if len(out) >= _MAX_LINKS:
            break
    return tuple(out)


def _richer(a: FetchResult | None, b: FetchResult | None) -> FetchResult | None:
    """The fuller of two held-thin results, either of which may be None — so seeding the
    recovery ladder with an already-held partial page can only add a candidate, never
    displace a better one."""
    if a is None:
        return b
    if b is None:
        return a
    return a if a.total_chars >= b.total_chars else b


class WebFetcher:
    """Fetch and extract a single URL. `transport` is injectable so tests run
    without network; when a transport is supplied (tests) the SSRF host check is
    skipped, since there is no real network to reach. `reader_url`, if configured,
    is a pinned reader endpoint the fetch falls back to when a direct fetch is
    blocked or comes back empty (see `_fetch_via_reader`)."""

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        reader_url: str = "",
        solver_url: str = "",
        solver_proxy_url: str = "",
        reader_proxy_url: str = "",
        solver_first_domains: Sequence[str] = (),
        tavily_url: str = "",
        tavily_extract_depth: str = "advanced",
        tavily_settings: TavilySettingsProvider | None = None,
        tavily_first_hosts: TavilyFirstHosts | None = None,
        record_solver_failed: RecordSolverFailed | None = None,
        tavily_cache_ttl_s: float = _TAVILY_CACHE_TTL_S,
        clock: Callable[[], float] = time.monotonic,
        tavily_health: TavilyHealth | None = None,
        network_backend: httpcore.AsyncNetworkBackend | None = None,
        wikimedia: WikimediaGate | None = None,
    ):
        self._transport = transport
        # The socket layer under the pinned direct-fetch transport (`netguard`); None is the
        # real one. A test injects a fake to stage DNS rebinding with no network.
        self._network_backend = network_backend
        # One fetcher serves the whole process, so this gate is box-wide: every agent and
        # helper fetching from Wikimedia shares its slots and its 429 cooldown.
        self._wikimedia = wikimedia or WikimediaGate()
        # Shared with web_search's Tavily leg: a spent quota or rejected key observed here is
        # the same owner-visible state, and a cooldown skips a call that would fail anyway.
        self._tavily_health = tavily_health
        self._reader_url = reader_url.rstrip("/")
        # A pinned bot-challenge solver (Byparr / FlareSolverr-compatible) the fetch escalates
        # to when the reader itself returns a challenge interstitial. Empty = tier disabled.
        self._solver_url = solver_url.rstrip("/")
        self._solver_proxy_url = solver_proxy_url
        self._reader_proxy_url = reader_proxy_url
        # Domains whose fetches go straight to the solver, skipping the direct+reader legs that
        # only fail on them (a hard bot-wall that 401s the fetch and 429s the reader). Lowercased
        # for a case-insensitive host suffix match.
        self._solver_first_domains = tuple(
            d.strip().lower().lstrip(".") for d in solver_first_domains if d.strip()
        )
        # The HOSTED Tavily Extract tier — a fourth recovery leg (after direct → reader → solver)
        # that renders + un-walls the page on Tavily's cloud (docs/plans/TAVILY_FETCH_TIER_PLAN.md).
        # `tavily_url` is the pinned base URL (empty ⇒ tier off entirely); `tavily_settings`, when
        # given, is a live async provider returning (enabled, api_key) read fresh per fetch — the
        # PWA toggle + key, so the tier flips with no restart. The tier fires only when the URL is
        # set AND the provider reports enabled AND a key is present; None provider = tier off.
        self._tavily_url = tavily_url.rstrip("/")
        self._tavily_extract_depth = tavily_extract_depth
        self._tavily_settings = tavily_settings
        # Learned Tavily-first routing: a lookup of the domains byparr missed-but-Tavily-recovered
        # (so they skip the doomed on-box legs) and a recorder that adds a domain when Tavily saves
        # a fetch the on-box solver genuinely missed. Both None ⇒ that half is off.
        self._tavily_first_hosts = tavily_first_hosts
        self._record_solver_failed = record_solver_failed
        # Repeat-extract cache, keyed by URL, holding the (text, final_url) of a SUCCESSFUL Tavily
        # extraction so a re-fetch of the same URL within the TTL costs no second paid call. Only
        # the fetch tier reads/writes it; the diagnostic `tavily_probe` always calls live (a test
        # must hit the real key). `timer` threads an injectable clock for deterministic expiry
        # tests; None when disabled (`tavily_cache_ttl_s <= 0`).
        self._tavily_cache: TTLCache[str, tuple[str, str]] | None = (
            TTLCache(maxsize=_TAVILY_CACHE_MAX, ttl=tavily_cache_ttl_s, timer=clock)
            if tavily_cache_ttl_s > 0
            else None
        )

    def _direct_transport(self) -> httpx.AsyncBaseTransport:
        """A fresh transport for a direct fetch of a model-supplied URL: one that dials only the
        public address it validated, so DNS rebinding between the host check and the connect
        cannot land on a private one. The reader/solver/Tavily legs do not use it — their
        endpoints are pinned, and the reader and solver are on-box by design."""
        return pinned_transport(self._transport, inner=self._network_backend)

    def _prefers_solver(self, url: str) -> bool:
        """Whether `url`'s host is (or is a subdomain of) a configured solver-first domain — so a
        known hard-wall origin skips the direct+reader tiers. Off entirely when the solver tier is
        unconfigured (nothing to prefer) or the list is empty."""
        if not self._solver_url or not self._solver_first_domains:
            return False
        host = (urlparse(url).hostname or "").lower()
        return any(host == d or host.endswith(f".{d}") for d in self._solver_first_domains)

    async def _prefers_tavily(self, url: str) -> bool:
        """Whether `url`'s host is on the LEARNED Tavily-first set — a domain byparr genuinely
        missed but Tavily recovered (recorded as `solver_failed`), so it skips the doomed
        direct→reader→byparr legs and goes straight to Tavily. Off when the tier is unwired or no
        lookup is injected; the actual enabled/key gate lives in `_fetch_via_tavily`, so a listed
        host with the toggle off simply falls through to the normal path. Exact-host match, the
        same key the recorder normalizes to (a bare lowercase host)."""
        if not self.tavily_wired or self._tavily_first_hosts is None:
            return False
        host = (urlparse(url).hostname or "").lower()
        if not host:
            return False
        return host in await self._tavily_first_hosts()

    @property
    def solver_enabled(self) -> bool:
        """Whether the challenge-solver tier is configured (a `solver_url` is set)."""
        return bool(self._solver_url)

    async def solve(
        self, url: str, *, offset: int = 0, find: str = "", find_regex: bool = False
    ) -> FetchResult | None:
        """Force ONLY the challenge-solver tier for `url`, skipping the direct + reader legs — the
        explicit entry point the debug console uses to exercise byparr in isolation. Returns the
        solved page, or None when the solver is unconfigured, errors, or hands back a page that is
        itself still a challenge/search-form (a miss). The normal `fetch()` path is unchanged; this
        just exposes the tier `fetch` already reaches internally so a walled URL can be probed
        against the stealth browser alone, without a doomed direct fetch first."""
        return await self._fetch_via_solver(url, offset=offset, find=find, find_regex=find_regex)

    @property
    def tavily_wired(self) -> bool:
        """Whether the hosted Tavily tier is WIRED (a base URL + a settings provider are set).
        This does NOT reflect the live toggle/key — those are read async in `_fetch_via_tavily`;
        the debug route uses this only to tell "not configured at all" from "configured but a
        miss / disabled / no key"."""
        return bool(self._tavily_url and self._tavily_settings is not None)

    async def tavily(
        self, url: str, *, offset: int = 0, find: str = "", find_regex: bool = False
    ) -> FetchResult | None:
        """Force ONLY the hosted Tavily Extract tier for `url`, skipping the direct/reader/solver
        legs — the debug-console entry point that exercises Tavily in isolation (and the Settings
        "Test key" button). Returns the extracted page, or None when the tier is disabled/keyless,
        Tavily errors, or the extracted content is itself a challenge/paywall (a miss). Mirrors
        `solve()` for byparr; the normal `fetch()` path is unchanged."""
        return await self._fetch_via_tavily(url, offset=offset, find=find, find_regex=find_regex)

    async def fetch(
        self,
        url: str,
        *,
        offset: int = 0,
        find: str = "",
        find_regex: bool = False,
        method: str = "GET",
        body: str = "",
        content_type: str = "application/json",
    ) -> FetchResult:
        """Fetch `url` and return one window of its extracted text. `offset` pages through a
        long page (window = `full_text[offset : offset+_MAX_CHARS]`). `find`, if given, jumps
        the window to the first occurrence of that keyword at/after `offset` and attaches the
        match map — so the model targets the right SECTION of a big page instead of reading
        (or blindly guessing an offset into) the whole thing.

        `method="POST"` sends `body` (with `content_type`) to a JSON/search API endpoint
        instead of a plain GET — the same SSRF host/redirect guard, no reader/solver
        escalation (those render a GET URL), no youtube path. A JSON response comes back
        pretty-printed; anything else is extracted like a text page.

        A first-page GET that reads as a location/store picker comes back flagged `gated`."""
        result = await self._fetch_ladder(
            url,
            offset=max(0, offset),
            find=find,
            find_regex=find_regex,
            method=method,
            body=body,
            content_type=content_type,
        )
        first_page = offset <= 0 and not find and method.upper() != "POST"
        if first_page and looks_like_location_gate(result.title, result.full_text or result.text):
            log.info("web.location_gate", url=url, chars=result.total_chars)
            return replace(result, gated=True)
        return result

    async def _fetch_ladder(
        self,
        url: str,
        *,
        offset: int,
        find: str,
        find_regex: bool,
        method: str,
        body: str,
        content_type: str,
    ) -> FetchResult:
        """`fetch` without the gate verdict: the direct → reader → solver → Tavily ladder."""
        if method.upper() == "POST":
            return await self._fetch_post(
                url,
                body=body,
                content_type=content_type,
                offset=offset,
                find=find,
                find_regex=find_regex,
            )
        # A LEARNED hard-for-on-box domain (byparr missed it, Tavily recovered it — recorded as
        # `solver_failed`): try Tavily FIRST to skip the doomed direct→reader→byparr legs. It wins
        # outright only on a RICH result (>= _MIN_RECOVERED_CHARS, the same bar every other tier
        # clears) — a thin shell escalates instead of short-circuiting the on-box legs, and is
        # carried as `seed_thin` so it still competes as the last-resort fallback (never lost, never
        # re-fetched). A miss/thin falls through to the ordinary path; `skip_tavily` there avoids
        # re-running the tier we just tried. Precedes the solver-first shortcut so a rich hit never
        # pays a byparr-first solve; a thin/miss still falls through to it.
        tavily_first_tried = await self._prefers_tavily(url)
        tavily_first_thin: FetchResult | None = None
        if tavily_first_tried:
            extracted = await self._fetch_via_tavily(
                url, offset=offset, find=find, find_regex=find_regex
            )
            if extracted is not None and extracted.total_chars >= _MIN_RECOVERED_CHARS:
                return extracted
            tavily_first_thin = extracted  # None, or a sub-threshold shell held as a fallback
            log.info("web.tavily_first_missed", url=url)
        # A known hard-wall domain (Reuters/WSJ/…): go straight to the stealth-browser solver
        # instead of paying a direct 401 + reader 429 that always fail. A solver miss falls
        # through to the ordinary path (so a byparr outage degrades to the old behavior, never
        # a hard failure); `skip_solver` there avoids re-running the solver we just tried, and a
        # GENUINE miss here (not an outage) still lets a later Tavily success record the domain.
        solver_first_tried = self._prefers_solver(url)
        solver_first_missed = False
        if solver_first_tried:
            solved, outcome = await self._run_solver(
                url, offset=offset, find=find, find_regex=find_regex
            )
            if solved is not None and solved.text.strip():
                return solved
            solver_first_missed = outcome is _SolverOutcome.MISS
            log.info("web.solver_first_missed", url=url)
        try:
            result = await self._fetch_direct(url, offset=offset, find=find, find_regex=find_regex)
        except (RateLimitedError, HardBlockError):
            raise
        except SearchFormError:
            # An un-queried search form: the reader/solver can't submit it either, so recovery
            # would only burn latency. Surface the "query not executed" observation directly.
            raise
        except WebFetchError as exc:
            # A bot-wall (403/429/challenge) or unreachable host: escalate to the recovery
            # tiers (reader, then solver), which render the page from a real browser and get
            # past what blocked us. But a definitive 404/410 means the page does not exist —
            # a renderer would only return the origin's soft "no such page" stub, which has
            # enough text to read as a successful fetch and hide the miss. Re-raise so the
            # model SEES the 404 and corrects the URL instead of quietly reading an empty stub.
            if exc.status not in _GONE_STATUSES:
                recovered = await self._recover(
                    url,
                    offset=offset,
                    find=find,
                    find_regex=find_regex,
                    require_text=False,
                    skip_solver=solver_first_tried,
                    skip_tavily=tavily_first_tried,
                    solver_already_missed=solver_first_missed,
                    seed_thin=tavily_first_thin,
                )
                if recovered is not None:
                    return recovered
            raise
        # Only the FIRST page's thinness (with no keyword miss) signals a JS-rendered shell
        # worth recovering; a thin window at offset>0, or a `find` that just didn't match,
        # is not a shell.
        first_page = offset == 0 and not find
        # Escalate on an EMPTY extraction (as always) and now equally on a THIN one carrying
        # JS-app evidence. Emptiness alone was too narrow a trigger: it let the direct tier
        # win at a single character while every recovery tier must clear
        # `_MIN_RECOVERED_CHARS`, so an SPA shell that leaked a few words of chrome
        # short-circuited the ladder and was handed back as a page with nothing on it.
        # (`_looks_like_js_app` already requires a thin extraction, so the flag alone is the
        # "thin AND JS evidence" condition — re-testing the length here would only introduce a
        # second, subtly different bar.)
        js_shell = first_page and result.js_shell
        if first_page and (not result.text.strip() or js_shell):
            # A JS-rendered shell our static extractor can't see — a renderer runs the page's
            # scripts and returns the content that wasn't in the served HTML. The shell we
            # already hold is seeded as the thin fallback so escalation can only improve on
            # it, never lose it.
            recovered = await self._recover(
                url,
                offset=offset,
                find=find,
                find_regex=find_regex,
                require_text=True,
                skip_solver=solver_first_tried,
                skip_tavily=tavily_first_tried,
                solver_already_missed=solver_first_missed,
                seed_thin=_richer(tavily_first_thin, result if result.text.strip() else None),
            )
            if recovered is not None:
                # A recovery that is ITSELF still thin has not painted the app either (the
                # reader rendering a shell as its bare title). Carry the flag so the tool
                # reports an unrendered page instead of passing a few words off as content.
                # The rendered text wins, but the shell's embedded data is kept: it is often
                # the very fact the rendered page shows after a click.
                if result.structured and not recovered.structured:
                    recovered = replace(recovered, structured=result.structured)
                if js_shell and recovered.total_chars < _MIN_RECOVERED_CHARS:
                    log.info("web.js_shell_unrecovered", url=url, chars=recovered.total_chars)
                    return replace(recovered, js_shell=True)
                return recovered
            if js_shell:
                log.info("web.js_shell_unrecovered", url=url, chars=result.total_chars)
        return result

    async def _recover(
        self,
        url: str,
        *,
        offset: int,
        find: str,
        find_regex: bool,
        require_text: bool,
        skip_solver: bool = False,
        skip_tavily: bool = False,
        solver_already_missed: bool = False,
        seed_thin: FetchResult | None = None,
    ) -> FetchResult | None:
        """Try the recovery tiers in order — the reader, the heavier on-box challenge solver, then
        the hosted Tavily Extract tier — returning the first that yields a usable (non-challenge)
        page, else None. Each tier returns None when it is unconfigured, fails, or hands back a
        challenge interstitial, so escalation is simply "try the next one". `require_text`
        additionally rejects an empty result (the JS-shell case, where a tier that renders nothing
        hasn't recovered). `skip_solver` drops the on-box solver tier and `skip_tavily` the Tavily
        tier — set when that tier already ran upstream (solver-first / tavily-first) and missed, so
        it isn't re-run. `seed_thin` pre-loads the held fallback with a sub-threshold result an
        upstream tavily-first attempt already produced, so a thin hosted extraction still competes
        as the last resort without being re-fetched.

        Tavily is LAST so the free on-box tiers run first and the paid hosted tier is reached only
        when everything on-box fails (docs/plans/TAVILY_FETCH_TIER_PLAN.md). The domain is recorded
        for Tavily-first routing (`_record_solver_failed`) ONLY when Tavily WINS the fetch outright
        (clears `_MIN_RECOVERED_CHARS`) on a page the on-box solver GENUINELY missed (this call, or
        upstream via `solver_already_missed` — a real miss, never an outage/unconfigured). Gating on
        a genuine WIN, not merely non-empty text, is deliberate: a thin Tavily shell that loses to a
        richer reader result must not teach the router to skip the on-box legs next time.

        A tier that returns only a THIN shell (fewer than `_MIN_RECOVERED_CHARS` of extracted
        text — a blocked origin the reader rendered as bare title) does not win outright: it is
        held as a fallback while escalation continues, so the heavier solver still gets a shot
        at the real content. Without this a near-empty reader result short-circuited the solver,
        which is why the byparr tier was never exercised on a bot-walled news source. If no tier
        clears the bar, the RICHEST thin result is returned — never discarded — so nothing is
        lost and the fuller of two partial recoveries wins."""
        thin: FetchResult | None = seed_thin

        def consider(recovered: FetchResult | None) -> FetchResult | None:
            """A tier result: return it when it clears the recovered-chars bar (the caller returns
            it), else hold the richest sub-threshold shell as the fallback and return None."""
            nonlocal thin
            if recovered is None or (require_text and not recovered.text.strip()):
                return None
            if recovered.total_chars >= _MIN_RECOVERED_CHARS:
                return recovered
            if thin is None or recovered.total_chars > thin.total_chars:
                thin = recovered
            return None

        won = consider(
            await self._fetch_via_reader(url, offset=offset, find=find, find_regex=find_regex)
        )
        if won is not None:
            return won

        solver_missed = solver_already_missed
        if not skip_solver:
            result, outcome = await self._run_solver(
                url, offset=offset, find=find, find_regex=find_regex
            )
            solver_missed = solver_missed or outcome is _SolverOutcome.MISS
            won = consider(result)
            if won is not None:
                return won  # the solver won, so Tavily is never reached and nothing is recorded

        if not skip_tavily:
            won = consider(
                await self._fetch_via_tavily(url, offset=offset, find=find, find_regex=find_regex)
            )
            # Learn the domain only when Tavily WON (cleared the bar) a page the on-box solver
            # genuinely missed — so the next fetch routes straight here. A thin Tavily shell that
            # `consider` merely held (won is None) is NOT a recovery worth rerouting for.
            record = self._record_solver_failed
            if won is not None and solver_missed and record is not None:
                await record(url)
            if won is not None:
                return won

        return thin

    async def fetch_bytes(
        self,
        url: str,
        *,
        max_bytes: int = _MAX_IMAGE_BYTES,
        as_image: bool = False,
        referer: str = "",
    ) -> tuple[str, bytes]:
        """Fetch a URL's RAW bytes (a binary resource — an image) following redirects
        through the SAME per-hop SSRF guard as `fetch` (`_send_following_safe_redirects`:
        httpx auto-redirect is off, every hop's host is re-checked), capped at `max_bytes`.
        With `as_image`, asks as a browser asks for an <img> and reads a web page answer only
        to `_IMAGE_PAGE_BYTES`; `referer` is the page the resource was found on, if any. Other
        callers (the GitHub reader's repo page, a JSON fetch) keep the page headers and cap.
        Returns (content_type, body); does NOT interpret the body — the caller validates it
        is really an image. Raises `WebFetchError` on a bad scheme/host/hop or an
        unreachable/errored response. No reader fallback (that endpoint returns markdown,
        not image bytes)."""
        headers = dict(IMAGE_HEADERS if as_image else BROWSER_HEADERS)
        if referer:
            headers["Referer"] = referer
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
            ) as client:
                resp = await self._send_following_safe_redirects(
                    client, "GET", url, headers=headers
                )
                content_type = resp.headers.get("content-type", "")
                cap = max_bytes
                if as_image and "html" in content_type.lower():
                    cap = min(cap, _IMAGE_PAGE_BYTES)
                body, _ = await _read_capped(resp, max_bytes=cap)
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            log.warning("web.fetch_bytes_failed", error=repr(exc), status=status)
            raise WebFetchError(_fetch_error_message(status), status=status) from exc
        return content_type, body

    async def fetch_file(self, url: str, *, max_bytes: int, page_bytes: int) -> FetchedFile:
        """Download a file a tool keeps (`save_file`): `fetch_bytes`' per-hop SSRF guard, but
        an HTML answer is read only to `page_bytes` (the caller lists the page's media rather
        than storing it), and the result says whether the cap cut the body, so a half file is
        refused instead of stored. `_TIMEOUT` is per read, so a big file on a live connection
        finishes; `_FILE_DEADLINE` bounds one that trickles."""
        try:
            async with asyncio.timeout(_FILE_DEADLINE):
                async with httpx.AsyncClient(
                    timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
                ) as client:
                    resp = await self._get_following_safe_redirects(client, url)
                    content_type = resp.headers.get("content-type", "")
                    cap = page_bytes if "html" in content_type.lower() else max_bytes
                    body, truncated = await _read_capped(resp, max_bytes=cap)
                    return FetchedFile(
                        content_type=content_type,
                        body=body,
                        truncated=truncated,
                        final_url=str(resp.url),
                        disposition=resp.headers.get("content-disposition", ""),
                        status=resp.status_code,
                    )
        except TimeoutError:
            raise WebFetchError(
                "the download took too long and was stopped", transient=True
            ) from None
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            log.warning("web.fetch_file_failed", error=repr(exc), status=status)
            raise WebFetchError(_fetch_error_message(status), status=status) from exc

    async def _fetch_direct(
        self, url: str, *, offset: int = 0, find: str = "", find_regex: bool = False
    ) -> FetchResult:
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
            ) as client:
                resp = await self._get_following_safe_redirects(client, url)
                content_type = resp.headers.get("content-type", "")
                final_url = str(resp.url)
                if not _is_textual(content_type) and "pdf" not in content_type.lower():
                    await resp.aclose()
                    kind = content_type or "unknown"
                    raise WebFetchError(f"that URL is not a text page ({kind})")
                body, body_truncated = await _read_capped(resp)
        except httpx.HTTPError as exc:
            # Carry the real HTTP status so the model can tell a definitive 404 (wrong /
            # non-existent URL — search for the right one) from a transient glitch, rather
            # than reading the same "couldn't fetch right now" for both.
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            # A timeout/DNS/connection error (no HTTP status) or a 5xx is the site glitching,
            # not blocking us — mark it transient so the domain-skip recorder ignores it. A 4xx
            # (a real refusal) stays non-transient, the only kind worth blocklisting.
            transient = status is None or status >= 500
            log.warning("web.fetch_failed", error=repr(exc), status=status)
            raise WebFetchError(
                _fetch_error_message(status), status=status, transient=transient
            ) from exc
        raw_html = ""
        if "pdf" in content_type.lower():
            # A linked PDF (common in research) is real text, not a dead end: pull its
            # text layer with PyMuPDF rather than refusing the way a binary body is.
            title, text, links = "", _extract_pdf_text(body), ()
        elif "html" in content_type.lower():
            raw_html = body.decode(_charset(content_type) or "utf-8", errors="replace")
            title, text, hrefs = _extract_html(raw_html, base=final_url)
            links = _collect_links(hrefs, base=final_url)
        else:
            text = body.decode(_charset(content_type) or "utf-8", errors="replace").strip()
            title, links = "", ()
        if _is_hard_block_page(text):
            raise _hard_block_error(final_url, "direct")
        # A bot-wall that answered 200 with a challenge page (not the article): raise rather
        # than return the junk, so it never becomes a cited source. Status stays None, so
        # `fetch` still tries the reader — the same recovery a 403 bot-wall gets.
        if _is_challenge_page(title, text):
            log.warning("web.challenge_blocked", url=final_url, via="direct", title=title[:80])
            raise WebFetchError("that URL returned a bot-challenge page, not its content")
        # A metered/subscriber wall served in place of the article: raise (non-transient, so the
        # handler records the domain for the 24h skip) rather than cite a "subscribe to read"
        # stub as content. Status stays None, so `fetch` still tries the reader — which may
        # render the article past a soft wall, exactly as it does for a bot-challenge.
        if _is_paywall_page(title, text):
            log.warning("web.paywall_blocked", url=final_url, via="direct", title=title[:80])
            raise WebFetchError(
                "that URL is a paywalled/subscriber-only page, not readable content",
                transient=False,
            )
        # An un-queried search form (a dynamic gov portal served as its empty form): raise a
        # DISTINCT error so `fetch()` surfaces "the query was not executed" WITHOUT trying the
        # reader/solver — a renderer can't submit the form, so that recovery is pure waste.
        if _is_search_form_page(title, text, raw_html):
            log.info("web.search_form_detected", url=final_url, via="direct", title=title[:80])
            raise SearchFormError(_SEARCH_FORM_MESSAGE)
        # Window the full text at `offset` (pagination), or jump it to a `find` keyword;
        # `total_chars` lets the tool tell the model whether more remains. `truncated` means
        # the FULL text is itself short of the real page because the download hit the byte
        # cap — not recoverable by paging.
        windowed = _window_and_find(
            text,
            url=final_url,
            title=title,
            links=links,
            offset=offset,
            find=find,
            find_regex=find_regex,
            body_truncated=body_truncated,
            tier="direct",
        )
        # A JS app's un-rendered shell is FLAGGED, never raised: unlike a bot-wall or a
        # paywall the origin is not refusing us — the page is real and simply needs a
        # browser. `fetch` escalates on the flag (the raw HTML the detector needs is local to
        # this method, so the verdict has to be taken here) and, when nothing renders it,
        # hands the flag to the tool to explain the miss.
        structured = await self._structured(raw_html, final_url)
        if structured:
            windowed = replace(windowed, structured=structured)
        if _looks_like_js_app(raw_html, text):
            return replace(windowed, js_shell=True)
        return windowed

    async def _structured(self, raw_html: str, url: str) -> str:
        """`raw_html`'s embedded data; for a Gatsby page also its same-origin page-data.json,
        fetched through the same per-hop SSRF guard. Never fails the fetch."""
        extra: list[str] = []
        page_data = gatsby_page_data_url(url) if is_gatsby(raw_html) else None
        if page_data is not None:
            try:
                async with httpx.AsyncClient(
                    timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
                ) as client:
                    resp = await self._get_following_safe_redirects(client, page_data)
                    body, _ = await _read_capped(resp)
                extra = gatsby_lines(body.decode("utf-8", errors="replace"))
            except Exception as exc:  # noqa: BLE001 - page-data is a bonus; never fail the fetch
                log.info("web.gatsby_page_data_missed", url=page_data, error=repr(exc))
        try:
            return embedded_data(raw_html, extra=extra)
        except Exception as exc:  # noqa: BLE001 - same: the page text still goes back
            log.warning("web.structured_failed", url=url, error=repr(exc))
            return ""

    async def _fetch_post(
        self,
        url: str,
        *,
        body: str,
        content_type: str,
        offset: int = 0,
        find: str = "",
        find_regex: bool = False,
    ) -> FetchResult:
        """POST `body` to `url` and window the response — for hitting a JSON/search API
        endpoint the GET-only path can't reach. Shares the GET path's SSRF discipline
        EXACTLY (`_send_following_safe_redirects`: httpx auto-redirect off, every hop's host
        re-checked), so a POST can't be pointed at the box's own services or 30x its way
        there. The request body is capped (`_MAX_POST_BODY`) and the response bounded
        (`_read_capped`) like a GET. No reader/solver escalation (those render a GET URL) and
        no youtube path — this is a bare API call. A JSON response is returned pretty-printed;
        any other text body is extracted like an HTML/text page."""
        payload = body.encode("utf-8")
        if len(payload) > _MAX_POST_BODY:
            raise WebFetchError("that POST body is too large to send")
        headers = {
            **BROWSER_HEADERS,
            "Content-Type": content_type,
            # Ask for JSON first — these endpoints are APIs — but accept a text/HTML body too.
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        }
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
            ) as client:
                resp = await self._send_following_safe_redirects(
                    client, "POST", url, headers=headers, content=payload
                )
                resp_content_type = resp.headers.get("content-type", "")
                final_url = str(resp.url)
                if not _is_textual(resp_content_type) and "pdf" not in resp_content_type.lower():
                    await resp.aclose()
                    kind = resp_content_type or "unknown"
                    raise WebFetchError(f"that endpoint did not return a text response ({kind})")
                raw, body_truncated = await _read_capped(resp)
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            transient = status is None or status >= 500
            log.warning("web.fetch_post_failed", error=repr(exc), status=status)
            raise WebFetchError(
                _fetch_error_message(status), status=status, transient=transient
            ) from exc
        decoded = raw.decode(_charset(resp_content_type) or "utf-8", errors="replace")
        if "json" in resp_content_type.lower():
            title, text = "", _pretty_json(decoded)
        elif "html" in resp_content_type.lower():
            title, text, _ = _extract_html(decoded, base=final_url)
        else:
            title, text = "", decoded.strip()
        return _window_and_find(
            text,
            url=final_url,
            title=title,
            links=(),
            offset=offset,
            find=find,
            find_regex=find_regex,
            body_truncated=body_truncated,
            tier="direct",
        )

    async def fetch_feed(self, url: str) -> bytes:
        """GET an RSS/Atom feed URL through the shared SSRF guard + byte cap and return its RAW
        BYTES for offline parsing (jbrain.web.feeds.parse_feed → feedparser). Direct-only: no
        reader/solver escalation (those render a GET to markdown, useless for XML) and no
        youtube/paywall/challenge handling (a feed is data, not an article page). Presents as a
        browser (BROWSER_HEADERS) so a feed behind light bot management still answers; a hard
        block (403) or transport error raises WebFetchError and the FeedClient drops that feed."""
        headers = {
            **BROWSER_HEADERS,
            # Ask for a feed first, but accept anything — some hosts serve feeds as text/xml or
            # even text/html, so this is a hint, not a filter (parse_feed sniffs the body).
            "Accept": (
                "application/rss+xml, application/atom+xml, application/xml;q=0.9,"
                " application/json;q=0.8, */*;q=0.7"
            ),
        }
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
            ) as client:
                resp = await self._send_following_safe_redirects(
                    client, "GET", url, headers=headers
                )
                body, _truncated = await _read_capped(resp)
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            transient = status is None or status >= 500
            log.warning("web.feed_fetch_failed", url=url, status=status, error=repr(exc))
            raise WebFetchError(
                _fetch_error_message(status), status=status, transient=transient
            ) from exc
        return body

    async def fetch_html(
        self,
        url: str,
        *,
        method: str = "GET",
        body: str = "",
        content_type: str = "application/x-www-form-urlencoded",
    ) -> tuple[str, str]:
        """Fetch a portal result page and return `(final_url, raw decoded HTML/text)` through the
        SAME per-hop SSRF guard (`_send_following_safe_redirects`: httpx auto-redirect off, every
        hop's host re-validated), byte cap (`_read_capped`), and browser headers as `fetch()` —
        but with NO trafilatura extraction (a portal resolver parses the result rows itself) and
        NO reader/solver escalation. `method="POST"` sends `body` with `content_type` for a portal
        whose search answers a POST. Raises `WebFetchError` on a bad scheme/host/hop, a non-2xx,
        or a non-text body, exactly as `fetch()` does — so a resolver rides one guarded egress
        leg, never a bare `httpx` client. This is the single primitive the `portals/` adapters
        use to reach a pinned government portal (DYNAMIC_PORTAL_FETCH_PLAN.md)."""
        method = method.upper()
        headers: dict[str, str] = dict(BROWSER_HEADERS)
        content: bytes | None = None
        if method == "POST":
            payload = body.encode("utf-8")
            if len(payload) > _MAX_POST_BODY:
                raise WebFetchError("that POST body is too large to send")
            headers["Content-Type"] = content_type
            content = payload
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
            ) as client:
                resp = await self._send_following_safe_redirects(
                    client, method, url, headers=headers, content=content
                )
                resp_content_type = resp.headers.get("content-type", "")
                final_url = str(resp.url)
                if not _is_textual(resp_content_type):
                    await resp.aclose()
                    kind = resp_content_type or "unknown"
                    raise WebFetchError(f"that portal did not return a text response ({kind})")
                raw, _ = await _read_capped(resp)
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            log.warning("web.fetch_html_failed", error=repr(exc), status=status)
            raise WebFetchError(_fetch_error_message(status), status=status) from exc
        return final_url, raw.decode(_charset(resp_content_type) or "utf-8", errors="replace")

    async def submit_form(
        self,
        page_url: str,
        action_url: str,
        build_body: Callable[[str], str],
        *,
        content_type: str = "application/x-www-form-urlencoded",
    ) -> tuple[str, str]:
        """Prime a session on `page_url`, then POST a form to `action_url` on the SAME httpx
        client — so the session cookie the GET set (and any page-embedded CSRF token the caller
        reads out) ride the POST. `build_body(page_html)` is the caller's pure function that reads
        the primed page's hidden form fields (incl. a CSRF token) and returns the urlencoded POST
        body — HTML/form parsing stays in the resolver; egress stays here. BOTH hops run through
        the same per-hop SSRF guard (`_send_following_safe_redirects`), byte cap, and browser
        headers as `fetch()`; no reader/solver escalation. Returns `(final_url, html)` of the POST.
        This is the stateful GET→POST a session+CSRF gov-portal search needs (a browser's
        get-then-submit, minus the JS) — DYNAMIC_PORTAL_FETCH_PLAN.md P2."""
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._direct_transport(), follow_redirects=False
            ) as client:
                get_resp = await self._send_following_safe_redirects(
                    client, "GET", page_url, headers=BROWSER_HEADERS
                )
                if not _is_textual(get_resp.headers.get("content-type", "")):
                    await get_resp.aclose()
                    raise WebFetchError("that portal's search page did not return HTML")
                page_raw, _ = await _read_capped(get_resp)
                page_html = page_raw.decode(
                    _charset(get_resp.headers.get("content-type", "")) or "utf-8", errors="replace"
                )
                body = build_body(page_html)
                payload = body.encode("utf-8")
                if len(payload) > _MAX_POST_BODY:
                    raise WebFetchError("that portal form body is too large to send")
                headers = {
                    **BROWSER_HEADERS,
                    "Content-Type": content_type,
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": page_url,
                }
                post_resp = await self._send_following_safe_redirects(
                    client, "POST", action_url, headers=headers, content=payload
                )
                resp_content_type = post_resp.headers.get("content-type", "")
                final_url = str(post_resp.url)
                if not _is_textual(resp_content_type):
                    await post_resp.aclose()
                    kind = resp_content_type or "unknown"
                    raise WebFetchError(f"that portal did not return a text response ({kind})")
                raw, _ = await _read_capped(post_resp)
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            log.warning("web.submit_form_failed", error=repr(exc), status=status)
            raise WebFetchError(_fetch_error_message(status), status=status) from exc
        return final_url, raw.decode(_charset(resp_content_type) or "utf-8", errors="replace")

    async def _fetch_via_reader(
        self, url: str, *, offset: int = 0, find: str = "", find_regex: bool = False
    ) -> FetchResult | None:
        """Re-fetch `url` through the pinned reader endpoint, which renders the page
        and returns clean markdown. The reader base URL is owner-configured and trusted
        (like SearXNG), so it is NOT run through the SSRF guard — a self-hosted reader
        legitimately lives on an internal host (`http://reader:3000`). Only the public
        target URL travels in the path. Returns None when unconfigured or on any reader
        failure, so the caller falls back to the next tier / its original error."""
        if not self._reader_url:
            return None
        guard_public_host(url, skip_dns=self._transport is not None)  # the TARGET must be public
        target = f"{self._reader_url}/{url}"
        try:
            # Redirects are NOT followed: the reader runs hostile page JS on the fenced
            # network and is unguarded here, so a 3xx it returns would steer the api (on the
            # internal networks) at an internal service and launder that body back as page
            # text. A 3xx is a reader miss like any other non-2xx.
            async with httpx.AsyncClient(
                timeout=_TIMEOUT, transport=self._transport, follow_redirects=False
            ) as client:
                headers = {**BROWSER_HEADERS, "X-Respond-With": "markdown"}
                if self._reader_proxy_url:
                    # The reader's network has no gateway; this is its per-request proxy knob,
                    # beside the proxy env compose gives its Chromium.
                    headers["X-Proxy-Url"] = self._reader_proxy_url
                resp = await client.get(target, headers=headers)
                if resp.is_redirect:
                    log.warning("web.reader_redirect_refused", status=resp.status_code)
                    return None
                resp.raise_for_status()
                raw, body_truncated = await _read_capped(resp)
                text = raw.decode(
                    _charset(resp.headers.get("content-type", "")) or "utf-8", errors="replace"
                )
        except (httpx.HTTPError, WebFetchError) as exc:
            log.warning("web.reader_failed", error=repr(exc))
            return None
        clean = text.strip()
        if _is_hard_block_page(clean):
            raise _hard_block_error(url, "reader")
        # The reader can "succeed" (200) yet return the ORIGIN's bot-challenge interstitial
        # (Cloudflare "Update Browser Required", "Just a moment…") rendered as markdown, not
        # the article. Treat that as a reader miss — return None so `fetch` surfaces the
        # original block instead of laundering the challenge text into a cited source.
        if _is_challenge_page("", clean):
            log.warning("web.challenge_blocked", url=url, via="reader")
            return None
        return _window_and_find(
            clean,
            url=url,
            title="",
            links=(),
            offset=offset,
            find=find,
            find_regex=find_regex,
            body_truncated=body_truncated,
            tier="reader",
        )

    async def _fetch_via_solver(
        self, url: str, *, offset: int = 0, find: str = "", find_regex: bool = False
    ) -> FetchResult | None:
        """The solver tier as a plain None-or-result (used by `solve()` and the recovery loop).
        Delegates to `_run_solver`, discarding the outcome classification that only the learned
        Tavily-first routing needs."""
        result, _ = await self._run_solver(url, offset=offset, find=find, find_regex=find_regex)
        return result

    async def _run_solver(
        self, url: str, *, offset: int = 0, find: str = "", find_regex: bool = False
    ) -> tuple[FetchResult | None, _SolverOutcome]:
        """Re-fetch `url` through the pinned challenge-solver sidecar — Byparr or any
        FlareSolverr-compatible `POST /v1` API — returning BOTH the result and a classified
        `_SolverOutcome`. It drives a stealth browser that clears the JS / managed bot-challenge
        the plain reader can't, and returns the SOLVED page HTML, which we extract exactly like a
        direct fetch (so tables, links, and pagination all work). Like the reader the endpoint is
        owner-pinned and trusted, so it is NOT SSRF-guarded — only the public TARGET url is (it
        must be public), and only that url travels in the request body.

        Returns `(None, ...)` when unconfigured (UNCONFIGURED — no byparr to have failed), on any
        solver transport/HTTP error or malformed body (OUTAGE — byparr's fault, not the site's, so
        the learned routing never blames the domain), or when the solved page is ITSELF a
        challenge / search-form / empty (MISS — byparr ran but couldn't clear the wall, the signal
        that the domain is worth routing Tavily-first). The MISS/OUTAGE split is why this exists;
        both still surface an honest block to the caller."""
        if not self._solver_url:
            return None, _SolverOutcome.UNCONFIGURED
        guard_public_host(url, skip_dns=self._transport is not None)  # the TARGET must be public
        payload: dict[str, object] = {
            "cmd": "request.get",
            "url": url,
            "maxTimeout": _SOLVER_MAX_TIMEOUT_MS,
        }
        headers: dict[str, str] = {}
        if self._solver_proxy_url:
            # byparr's network has no gateway: its browser reaches the page through squid or not
            # at all. Byparr reads a per-request proxy from `X-Proxy-Server` (its request model
            # drops a body `proxy`); FlareSolverr proper reads the body field, so send both.
            headers["X-Proxy-Server"] = self._solver_proxy_url
            payload["proxy"] = {"url": self._solver_proxy_url}
        try:
            async with httpx.AsyncClient(timeout=_SOLVER_TIMEOUT, transport=self._transport) as c:
                resp = await c.post(f"{self._solver_url}/v1", json=payload, headers=headers)
                resp.raise_for_status()
                body = resp.json()
            solution = body.get("solution") if isinstance(body, dict) else None
            if not isinstance(solution, dict):
                return None, _SolverOutcome.OUTAGE  # byparr answered but malformed — its fault
            html = str(solution.get("response") or "")
            final_url = str(solution.get("url") or url)
        except (httpx.HTTPError, ValueError, WebFetchError) as exc:
            log.warning("web.solver_failed", error=repr(exc))
            return None, _SolverOutcome.OUTAGE
        if not html.strip():
            return None, _SolverOutcome.MISS  # byparr ran and returned an empty page — a real miss
        title, text, hrefs = _extract_html(html, base=final_url)
        if _is_hard_block_page(text):
            raise _hard_block_error(url, "solver")
        if _is_challenge_page(title, text):
            log.warning("web.challenge_blocked", url=url, via="solver", title=title[:80])
            return None, _SolverOutcome.MISS
        # A solved page that is itself just a search form is not recovered content — return None
        # so a form never becomes a cited source (mirrors the challenge seam).
        if _is_search_form_page(title, text, html):
            log.info("web.search_form_detected", url=final_url, via="solver")
            return None, _SolverOutcome.MISS
        log.info("web.solver_used", url=final_url)
        return (
            _window_and_find(
                text,
                url=final_url,
                title=title,
                links=_collect_links(hrefs, base=final_url),
                offset=offset,
                find=find,
                find_regex=find_regex,
                body_truncated=False,
                tier="solver",
            ),
            _SolverOutcome.OK,
        )

    async def _fetch_via_tavily(
        self, url: str, *, offset: int = 0, find: str = "", find_regex: bool = False
    ) -> FetchResult | None:
        """Re-fetch `url` through the HOSTED Tavily Extract API — the fourth recovery tier, which
        renders + un-walls the page on Tavily's cloud and returns clean content, extracted and
        windowed exactly like the reader path (so pagination / find / outline all work). Like the
        reader/solver the endpoint is owner-pinned and NOT SSRF-guarded — only the public TARGET
        url is (it must be public), and only that url (plus the owner's key, in the Authorization
        header) travels.

        The tier fires only when it is WIRED (a base URL + a settings provider) AND the live
        provider reports ENABLED with a KEY present — the PWA toggle + key, read fresh here so a
        flip/paste takes effect on the next fetch. Returns None when disabled/keyless, on any
        Tavily error, or when the extracted content is itself a challenge/paywall page (the same
        guards as every other tier) — so a walled page laundered through Tavily never becomes a
        cited source.

        A SUCCESSFUL extraction is cached by URL for the TTL, so a research fan's repeat opens of
        the same walled URL collapse to one paid call (a cache hit re-windows the stored text and
        skips the HTTP — the guards already passed when it was cached)."""
        if not self._tavily_url or self._tavily_settings is None:
            return None
        enabled, api_key = await self._tavily_settings()
        if not enabled or not api_key:
            return None
        guard_public_host(url, skip_dns=self._transport is not None)  # the TARGET must be public
        health = self._tavily_health
        cached = self._tavily_cache.get(url) if self._tavily_cache is not None else None
        if cached is None and health is not None and health.cooling_down():
            return None
        if cached is not None:
            text, final_url = cached
            log.info("web.tavily_used", url=final_url, cached=True)
        else:
            try:
                text, final_url = await self._tavily_extract(url, api_key)
            except (httpx.HTTPError, ValueError, WebFetchError) as exc:
                log.warning("web.tavily_failed", error=repr(exc))
                if health is not None and isinstance(exc, httpx.HTTPStatusError):
                    await health.failed(exc.response.status_code, "fetch")
                return None
            if health is not None:
                await health.succeeded("fetch")
            if not text.strip():
                return None
            # Tavily can hand back the origin's challenge/paywall wall rendered as clean text (it
            # extracted the wall, not the article). Treat that as a miss — the same seam the reader
            # path uses — so the block is never laundered into a cited source. NOT cached: a block
            # may be transient, and caching it would suppress a retry for the whole window.
            if _is_hard_block_page(text):
                raise _hard_block_error(url, "tavily")
            if _is_challenge_page("", text):
                log.warning("web.challenge_blocked", url=url, via="tavily")
                return None
            if _is_paywall_page("", text):
                log.warning("web.paywall_blocked", url=url, via="tavily")
                return None
            if self._tavily_cache is not None:
                self._tavily_cache[url] = (text, final_url)
            log.info("web.tavily_used", url=final_url)
        return _window_and_find(
            text,
            url=final_url,
            title="",
            links=(),
            offset=offset,
            find=find,
            find_regex=find_regex,
            body_truncated=False,
            tier="tavily",
        )

    async def _tavily_extract(self, url: str, api_key: str) -> tuple[str, str]:
        """The bare Tavily Extract call: POST the URL and return (extracted text, final url).
        Shared by the fetch tier (which swallows failures to None) and the diagnostic probe (which
        surfaces them) so the request shape lives in ONE place. RAISES httpx errors — the caller
        decides what to do with them. Tavily authenticates via the Authorization: Bearer header (a
        body `api_key` is rejected 401 by the current API); `urls` is a list per the docs;
        extract_depth chooses render aggressiveness (advanced un-walls harder at ~2x credits)."""
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        payload = {"urls": [url], "extract_depth": self._tavily_extract_depth}
        async with httpx.AsyncClient(timeout=_TAVILY_TIMEOUT, transport=self._transport) as c:
            resp = await c.post(f"{self._tavily_url}/extract", json=payload, headers=headers)
            resp.raise_for_status()
            body = resp.json()
        return _parse_tavily_extract(body, url)

    async def tavily_probe(self, url: str) -> tuple[bool, str]:
        """A VERBOSE diagnostic for the Settings "Test key" button — distinguishes every failure
        mode with a plain-English, actionable message instead of the fetch tier's silent None (the
        no-terminal owner has no logs to consult). Never raises. Returns (ok, detail): the tier
        unwired / disabled / keyless, a refused target (SSRF), a KEY REJECTION (401/403), a
        rate-limit (429), another Tavily/HTTP error, an empty result, a still-walled page, or a
        genuine success. Used ONLY by the owner-gated test route; the fetch tier is unchanged."""
        if not self._tavily_url or self._tavily_settings is None:
            return False, "Tavily isn't set up on this box."
        enabled, api_key = await self._tavily_settings()
        if not enabled:
            return False, "The tier is off — turn on 'Enable the tier' above, then test again."
        if not api_key:
            return False, "No API key is set — paste your tvly-… key above and Save & test."
        try:
            guard_public_host(url, skip_dns=self._transport is not None)
        except WebFetchError as exc:
            return False, str(exc)
        try:
            text, final_url = await self._tavily_extract(url, api_key)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in (401, 403):
                return False, (
                    f"Tavily rejected the key (HTTP {status}) — check it's the full tvly-… key "
                    "copied from app.tavily.com (API Keys)."
                )
            if status == 429:
                return False, (
                    "Tavily is rate-limiting this key (HTTP 429) — wait a moment, or check your "
                    "plan's quota at app.tavily.com."
                )
            return False, f"Tavily returned an error (HTTP {status})."
        except (httpx.HTTPError, ValueError):
            return False, "Couldn't reach Tavily — the box has no outbound access to it."
        if not text.strip():
            return False, f"Tavily reached the API but returned no content for {url}."
        if _is_challenge_page("", text) or _is_paywall_page("", text):
            return False, f"Tavily read {url}, but it's a challenge/paywall even for Tavily."
        return True, f"Tavily read {len(text)} chars from {final_url} — key works."

    async def _get_following_safe_redirects(
        self, client: httpx.AsyncClient, url: str
    ) -> httpx.Response:
        """GET `url` through the per-hop SSRF guard — the plain-fetch and file path."""
        return await self._send_following_safe_redirects(
            client, "GET", url, headers=BROWSER_HEADERS
        )

    async def _send_following_safe_redirects(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        content: bytes | None = None,
    ) -> httpx.Response:
        """Send `method` to `url`, validating the host of every hop against the SSRF blocklist
        and following up to `_MAX_REDIRECTS` redirects by hand (httpx auto-redirect is off, so
        a 30x to a private address can't slip past the per-hop check). Shared by the GET path
        and the POST path so both guard identically; a redirected POST re-sends its body to
        the re-validated host (a search API rarely redirects, but the guard holds if it does)."""
        for _hop in range(_MAX_REDIRECTS + 1):
            self._guard_host(url)
            resp = await self._send_one(client, method, url, headers=headers, content=content)
            if resp.is_redirect and resp.headers.get("location"):
                await resp.aclose()
                url = urljoin(url, resp.headers["location"])
                continue
            if resp.is_error:
                if resp.status_code in _BLOCK_PAGE_STATUSES:
                    await _raise_if_hard_block(resp, url)
                await resp.aclose()
                resp.raise_for_status()
            return resp
        raise WebFetchError("that URL redirected too many times")

    async def _send_one(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        content: bytes | None,
    ) -> httpx.Response:
        """One hop. A Wikimedia hop waits its turn in the box-wide gate (`wikimedia_gate`), goes
        out under an honest User-Agent, and holds its slot until the response is closed,
        so the cap counts downloads, not just header round-trips. A 429 there benches the host
        for every caller and is final (`RateLimitedError`)."""
        lane = wikimedia_gate.lane_for(url)
        if lane is None:
            return await client.send(
                client.build_request(method, url, headers=headers, content=content), stream=True
            )
        try:
            release = await self._wikimedia.acquire(lane)
        except wikimedia_gate.WikimediaBusy as busy:
            log.info("web.wikimedia_gate_refused", url=url, throttled=busy.throttled)
            if busy.throttled:
                raise RateLimitedError(str(busy), status=_RATE_LIMITED) from None
            raise RateLimitedError(str(busy), transient=True) from None
        backstop = asyncio.get_running_loop().call_later(wikimedia_gate.SLOT_BACKSTOP_S, release)
        try:
            resp = await client.send(
                client.build_request(
                    method, url, headers=wikimedia_gate.identified_headers(headers), content=content
                ),
                stream=True,
            )
        except BaseException:
            backstop.cancel()
            release()
            raise
        close = resp.aclose

        async def aclose_and_release() -> None:
            try:
                await close()
            finally:
                backstop.cancel()
                release()

        resp.aclose = aclose_and_release  # type: ignore[method-assign]
        if resp.status_code == _RATE_LIMITED:
            await resp.aclose()
            benched = self._wikimedia.rate_limited(lane, resp.headers.get("retry-after"))
            log.warning("web.wikimedia_rate_limited", url=url, lane=lane, cooldown_s=benched)
            raise RateLimitedError(wikimedia_gate.cooldown_message(benched), status=_RATE_LIMITED)
        return resp

    def _guard_host(self, url: str) -> None:
        """Refuse a non-http(s) URL, or one whose host resolves to a non-public
        address (the SSRF guard). Skipped under an injected transport (tests have no
        real network). Delegates to the shared `guard_public_host`."""
        guard_public_host(url, skip_dns=self._transport is not None)


def guard_public_host(url: str, *, skip_dns: bool = False) -> None:
    """Refuse a non-http(s) URL, or one whose host resolves to a private, loopback,
    link-local, or otherwise non-public address — the shared SSRF guard, reused by
    `WebFetcher` and the favicon fetcher (both GET a host derived from untrusted
    content). `skip_dns` bypasses the resolution check for tests with an injected
    transport (no real network to reach). Raises `WebFetchError` on a refused host."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise WebFetchError("only http(s) URLs can be fetched")
    if skip_dns:
        return
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 0, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        # A DNS miss is a transient/network condition, not the site refusing us — never a
        # reason to blocklist the domain, so mark it transient for the skip recorder.
        raise WebFetchError("that host could not be resolved", transient=True) from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not _is_public(ip):
            raise WebFetchError("that URL points at a non-public address")


_is_public = is_public_ip


def _body_decoder(content_encoding: str) -> Any:
    """A decompressor for at most one gzip or deflate layer (what httpx's default
    `Accept-Encoding` offers); None for an unencoded body. httpx itself would decode any
    stack a server names (`gzip, gzip, gzip`) whole per chunk, before a cap can apply: a
    few hundred bytes that inflate to gigabytes in one call."""
    coding = content_encoding.strip().lower()
    if coding in ("", "identity"):
        return None
    if coding in ("gzip", "x-gzip"):
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    if coding == "deflate":
        return _Deflate()
    raise WebFetchError(f"the site sent an encoding this fetch does not read ({coding[:40]})")


class _Deflate:
    """`deflate` as servers actually send it: zlib-wrapped per the RFC, or the raw stream
    some servers send instead (which browsers accept too), told apart on the first chunk."""

    def __init__(self) -> None:
        self._inner = zlib.decompressobj()
        self._started = False

    def decompress(self, data: bytes, max_length: int) -> bytes:
        if self._started:
            return self._inner.decompress(data, max_length)
        self._started = True
        try:
            return self._inner.decompress(data, max_length)
        except zlib.error:
            self._inner = zlib.decompressobj(-zlib.MAX_WBITS)
            return self._inner.decompress(data, max_length)

    @property
    def unconsumed_tail(self) -> bytes:
        return self._inner.unconsumed_tail

    @property
    def eof(self) -> bool:
        return self._inner.eof


async def _read_capped(resp: httpx.Response, *, max_bytes: int = _MAX_BYTES) -> tuple[bytes, bool]:
    """Read a streamed response body up to `max_bytes` and stop — so an oversized
    or endless response is truncated, never buffered whole into memory (DoS guard).
    The body is decoded here, not by httpx: raw bytes read are capped too, and the one
    decompressor allowed never yields more than the room left, so no encoding can
    inflate past the cap. Returns (body, truncated) where `truncated` is True when the
    cap was hit and the tail was dropped, so the caller can tell the model it saw only
    the head."""
    try:
        # Already read (only an in-memory test transport does that): nothing left to bound.
        held = resp.content
    except httpx.ResponseNotRead:
        pass
    else:
        await resp.aclose()
        return held[:max_bytes], len(held) > max_bytes
    try:
        decoder = _body_decoder(resp.headers.get("content-encoding", ""))
        out = bytearray()
        raw_read = 0
        truncated = False
        try:
            async for raw in resp.aiter_raw():
                raw_read += len(raw)
                if decoder is None:
                    out += raw
                else:
                    out += decoder.decompress(raw, max_bytes + 1 - len(out))
                    if decoder.unconsumed_tail:
                        truncated = True
                        break
                if len(out) > max_bytes:
                    truncated = True
                    break
                if raw_read > max_bytes:
                    # A compressed stream past the cap but already ended (trailing junk)
                    # lost nothing; one still going is cut.
                    truncated = decoder is None or not decoder.eof
                    break
        except zlib.error:
            raise WebFetchError("the site sent a body that does not decode") from None
    finally:
        await resp.aclose()
    if len(out) > max_bytes:
        truncated = True
    return bytes(out[:max_bytes]), truncated


def _is_textual(content_type: str) -> bool:
    ct = content_type.lower()
    return not ct or ct.startswith("text/") or "html" in ct or "json" in ct or "xml" in ct


def _parse_tavily_extract(body: object, fallback_url: str) -> tuple[str, str]:
    """The (text, final_url) from a Tavily Extract response, or ("", fallback_url) when the body
    isn't the expected shape. Tavily returns `{"results": [{"url", "raw_content"}], ...}`; we take
    the first result's cleaned content and its (possibly redirect-resolved) URL. Defensive on every
    field so a malformed body degrades to a miss (empty text) rather than crashing the tier."""
    results = body.get("results") if isinstance(body, dict) else None
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return "", fallback_url
    first = results[0]
    text = str(first.get("raw_content") or "").strip()
    final_url = str(first.get("url") or "").strip() or fallback_url
    return text, final_url


def _pretty_json(raw: str) -> str:
    """A JSON API body re-serialized indented so the model reads it as structured text
    (windowed by the same offset/find machinery as a page). A body that doesn't parse as
    JSON — despite the content-type — degrades to the raw text rather than erroring."""
    try:
        return json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        return raw.strip()


def _charset(content_type: str) -> str | None:
    """The charset declared in a Content-Type header (`text/html; charset=…`), or
    None — so a non-utf-8 page decodes with the bytes it was actually sent as."""
    for part in content_type.split(";")[1:]:
        key, _, value = part.strip().partition("=")
        if key.strip().lower() == "charset" and value.strip():
            return value.strip().strip('"').strip("'")
    return None


_MIN_ARTICLE_CHARS = 500  # below this, trust the simple full-page pass over trafilatura


def _extract_html(html: str, *, base: str) -> tuple[str, str, list[str]]:
    """(title, body markdown, hrefs) for an HTML page. The title and navigation links
    always come from the dependency-free `extract_page`. The body prefers trafilatura
    (a real readability engine — it isolates the article and drops the chrome our
    heuristic keeps) WHEN it returns a substantial article; on a short page, or one
    trafilatura declines (not article-shaped, or not installed), we keep `extract_page`'s
    full-page markdown. So a content-heavy page reads as clean as a third-party reader's
    output, while a simple page keeps the behavior it always had."""
    title, fallback_text, hrefs = extract_page(html, base=base)
    article = _trafilatura_markdown(html, base=base)
    text = article if len(article) >= _MIN_ARTICLE_CHARS else fallback_text
    return title, text, hrefs


def _trafilatura_markdown(html: str, *, base: str) -> str:
    """trafilatura's main-content extraction as markdown, or "" when it declines or is
    unavailable. Pure function over the HTML string — no network — so it runs the same
    under a test transport. Any failure degrades to the `extract_page` fallback."""
    try:
        import trafilatura
    except ImportError:
        return ""
    try:
        extracted = trafilatura.extract(
            html,
            url=base or None,
            output_format="markdown",
            include_links=True,
            include_tables=True,
        )
    except Exception as exc:  # trafilatura/lxml parse failure: fall back, never crash
        log.warning("web.trafilatura_failed", error=repr(exc))
        return ""
    return (extracted or "").strip()


def _extract_pdf_text(body: bytes) -> str:
    """The text layer of a fetched PDF via PyMuPDF (the same engine the ingest pipeline
    uses), pages joined in order. A scanned PDF with no text layer yields "" — the
    handler then reports the page had no readable text, as for any empty page."""
    import pymupdf

    parts: list[str] = []
    try:
        with pymupdf.open(stream=body, filetype="pdf") as doc:
            for page in doc:
                page_text = cast(str, page.get_text("text")).strip()
                if page_text:
                    parts.append(page_text)
    except Exception as exc:  # a truncated/corrupt PDF body: treat as unreadable
        log.warning("web.pdf_failed", error=repr(exc))
        return ""
    return "\n\n".join(parts).strip()
