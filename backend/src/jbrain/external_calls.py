"""Every call the box makes to an outside service, kept long enough to answer "how often".

The owner asked how often Tavily was used (2026-12-24) and the box could not say: the only
trace was a `web.tavily_used` log line, and the api container's log holds about fifteen
minutes. Brave had a monthly counter of its own; Tavily, the weather and geocoding APIs,
Gmail, GitHub and the public-records lookups had nothing that outlived the log. This is one
record for all of them, readable through the debug console (`GET /api/debug/external-calls`)
or its SQL, so a question about an outside service is answered from the box itself.

It hooks `httpx`, the one HTTP client the backend uses (`install` wraps `Client.send` and
`AsyncClient.send`), so a new integration is recorded the day it lands with no call site to
remember. What it keeps is deliberately thin: the service, host, method, the path's SHAPE
(only its leading lowercase words, as deep as that service's fixed routes go; never a name,
id, place or number), the status, how long it took, and an error's class name. Never a
header, a body, a query string or an error message, which are where keys and the owner's own
searches live.

What it skips:
- Hosts inside the box or the home network (a service name with no dot, `*.internal`,
  `*.local`, private addresses): those are the box talking to itself, not an outside service.
- A page fetched for the owner: anything through the pinned direct-fetch transport
  (`web_fetch`, favicons, captions) or a transport marked with `mark_untracked` (the Coder
  fetcher's egress proxy, and its once-a-minute public-address probe). That is reading, and
  listing every site read would be a browsing history, not API telemetry, even when the site
  is GitHub. An API client that reuses the pinned transport marks its own with `mark_api`
  (Moltbook), so its calls count while a Moltbook page the owner reads does not.

Narration, never part of the work: rows are buffered and written in batches on a background
task the call never awaits, and every failure is swallowed. A database hiccup can cost a row,
never a request.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import re
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, TypeVar

import httpx
import structlog
from sqlalchemy import text

from jbrain.db.session import SessionContext, scoped_session
from jbrain.web.netguard import PinnedTransport

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

_T = TypeVar("_T")

# A metered plan bills by the month, so a whole billing month must fit with room for the one
# before it to compare against.
RETENTION = timedelta(days=62)

# The service each known host is listed under. A host missing here is still recorded, under
# its own name; this map only gives the ones the owner pays for or asks about a stable name
# (and lets a known API through the pinned transport, which otherwise is browsing).
SERVICES: dict[str, str] = {
    # The open map places a state download reads (jbrain/mapplaces).
    "overturemaps-us-west-2.s3.us-west-2.amazonaws.com": "overture-maps",
    "api.tavily.com": "tavily",
    "api.search.brave.com": "brave",
    "api.open-meteo.com": "open-meteo",
    "geocoding-api.open-meteo.com": "open-meteo",
    "archive-api.open-meteo.com": "open-meteo",
    "api.weather.gov": "nws",
    "www.nhc.noaa.gov": "noaa",
    "mapservices.weather.noaa.gov": "noaa",
    "overpass-api.de": "overpass",
    "nominatim.openstreetmap.org": "nominatim",
    "gmail.googleapis.com": "gmail",
    "oauth2.googleapis.com": "google-auth",
    "accounts.google.com": "google-auth",
    "www.googleapis.com": "google",
    "api.github.com": "github",
    "github.com": "github",
    "codeload.github.com": "github",
    "raw.githubusercontent.com": "github",
    "rxnav.nlm.nih.gov": "rxnav",
    "connect.medlineplus.gov": "medlineplus",
    "www.courtlistener.com": "courtlistener",
    "www.wikidata.org": "wikidata",
    "npiregistry.cms.hhs.gov": "nppes",
    "www.federalregister.gov": "federal-register",
    "search.sunbiz.org": "sunbiz",
    "licenseesearch.fldfs.com": "fl-dfs",
    "grokipedia.com": "grokipedia",
    # The card scan's catalog and prices (jbrain/cards/catalog.py).
    "api.tcgdex.net": "tcgdex",
    # Graded card prices (jbrain/cards/graded.py).
    "www.pokemonpricetracker.com": "pokemonpricetracker",
    "www.moltbook.com": "moltbook",
    "moltbook.com": "moltbook",
}
# Hosts that come in numbered or lettered shards, matched by suffix.
_SUFFIX_SERVICES: tuple[tuple[str, str], ...] = (
    ("basemaps.cartocdn.com", "map-tiles"),
    ("tiles.openfreemap.org", "map-tiles"),
)

_INTERNAL_SUFFIXES = (".internal", ".local", ".lan", ".home.arpa", ".localhost")

# How deep each service's path is kept: its fixed routes only, never the part where a name, a
# repo, a place or a slug sits (`/page/<who>`, `/repos/<owner>`, `/gridpoints/<office>`). A
# service missing here keeps one segment.
_PATH_DEPTH: dict[str, int] = {
    "brave": 5,  # /res/v1/web/search
    "gmail": 5,  # /gmail/v1/users/me/messages
    "open-meteo": 2,  # /v1/forecast
    "moltbook": 3,  # /api/v1/posts
    "tcgdex": 3,  # /v2/en/cards
    "pokemonpricetracker": 3,  # /api/v2/cards
    # The first segment of a github.com / codeload / raw path is an account.
    "github": 0,
}
# A segment kept as written: a lowercase word or an API version. Anything else (a number, an id,
# a capitalized name, a file name) is masked even inside the kept depth.
_PLAIN_SEGMENT = re.compile(r"^(?:[a-z][a-z_-]{0,31}|v\d{1,2})$")
_UNTRACKED_MARK = "_jbrain_untracked"
_API_MARK = "_jbrain_api"

_CTX = SessionContext(principal_id="external-calls", principal_kind="owner")
_FLUSH_AFTER_SECONDS = 2.0
_WRITE_TIMEOUT_SECONDS = 5.0
# A runaway caller (a retry loop against a dead API) must not grow memory without limit
# while the database is away; past this the newest rows are dropped and the drop is logged.
_MAX_PENDING = 5000

_maker: async_sessionmaker[AsyncSession] | None = None
_source = ""
_loop: asyncio.AbstractEventLoop | None = None
_pending: list[dict[str, Any]] = []
_lock = threading.Lock()
_flush_task: asyncio.Task[None] | None = None
_sleeping = False
_dropped = 0
_installed = False


def _host(request: httpx.Request) -> str:
    return request.url.host.lower().rstrip(".")


def service_for(host: str) -> str | None:
    """The name a call to `host` is listed under, or None when it is not an outside service."""
    host = host.lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(_INTERNAL_SUFFIXES):
        return None
    try:
        return None if not ipaddress.ip_address(host).is_global else host
    except ValueError:
        pass
    if "." not in host:
        return None  # a compose service name: the box talking to itself
    if host in SERVICES:
        return SERVICES[host]
    for suffix, name in _SUFFIX_SERVICES:
        if host == suffix or host.endswith("." + suffix):
            return name
    return host


def path_shape(path: str, service: str = "") -> str:
    """The path cut to the service's fixed routes, any segment that is not a plain lowercase
    word masked, and `/…` where more was cut: `/v1/forecast` stays, `/page/Jeff_Hopkins` reads
    `/page/…`, `/dark_all/12/1130/1700.png` reads `/dark_all/…`. The query string is never
    part of `httpx.URL.path`, so it never reaches here."""
    segments = [s for s in path.split("/") if s]
    if not segments:
        return "/"
    depth = _PATH_DEPTH.get(service, 1)
    kept = "".join("/" + (s if _PLAIN_SEGMENT.match(s) else "*") for s in segments[:depth])
    return kept + ("/…" if len(segments) > depth else "")


def mark_untracked(transport: _T) -> _T:
    """Mark a transport whose calls are never recorded: one that fetches pages for the owner
    (the pinned transport is that already), or a probe that is not API use."""
    setattr(transport, _UNTRACKED_MARK, True)
    return transport


def mark_api(transport: _T) -> _T:
    """Mark a transport as an API client's own, so its calls are recorded even through the
    pinned transport the page fetcher also uses."""
    setattr(transport, _API_MARK, True)
    return transport


def _untracked(transport: object) -> bool:
    if getattr(transport, _API_MARK, False):
        return False
    return isinstance(transport, PinnedTransport) or bool(
        getattr(transport, _UNTRACKED_MARK, False)
    )


def configure(maker: async_sessionmaker[AsyncSession], *, source: str) -> None:
    """Wire the writer for this process (`source` is "api" or "worker") and hook httpx. Must be
    called on the process's event loop: a call from a worker thread hands its row back to it."""
    global _maker, _source, _loop
    _maker = maker
    _source = source
    _loop = asyncio.get_running_loop()
    install()


def reset() -> None:
    """Unwire the writer (tests, shutdown) and drop anything not yet written. The httpx hook
    stays: with no writer it records nothing."""
    global _maker, _source, _loop, _flush_task, _dropped
    if _flush_task is not None and not _flush_task.done():
        with contextlib.suppress(RuntimeError):  # its loop is already gone
            _flush_task.cancel()
    _maker = None
    _source = ""
    _loop = None
    _flush_task = None
    _dropped = 0
    with _lock:
        _pending.clear()


def _row(
    request: httpx.Request,
    service: str,
    started: datetime,
    elapsed: float,
    status: int | None,
    error: str,
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "at": started,
        "service": service,
        "host": _host(request),
        "method": request.method,
        "path": path_shape(request.url.path, service),
        "status": status,
        "ok": error == "" and status is not None and status < 400,
        "error": error,
        "duration_ms": max(0, round(elapsed * 1000)),
        "source": _source,
    }


def record_call(
    service: str, host: str, path: str, *, ok: bool, duration_ms: int, error: str = ""
) -> None:
    """One row for a call httpx never saw: a library with its own HTTP client (DuckDB reading
    a state's map places) is still an outside call the owner can count."""
    if _maker is None:
        return
    _record(
        {
            "id": uuid.uuid4(),
            "at": datetime.now(UTC),
            "service": service,
            "host": host,
            "method": "GET",
            "path": path_shape(path, service),
            "status": None,
            "ok": ok,
            "error": error,
            "duration_ms": max(0, duration_ms),
            "source": _source,
        }
    )


def _service_of(client: httpx.AsyncClient | httpx.Client, request: httpx.Request) -> str | None:
    if _maker is None:
        return None
    service = service_for(request.url.host)
    if service is None:
        return None
    return None if _untracked(getattr(client, "_transport", None)) else service


def _enqueue(row: dict[str, Any]) -> None:
    global _flush_task, _dropped
    with _lock:
        if len(_pending) >= _MAX_PENDING:
            _dropped += 1
            return
        _pending.append(row)
    if _flush_task is None or _flush_task.done():
        _flush_task = asyncio.get_running_loop().create_task(_flush_later())


def _record(row: dict[str, Any]) -> None:
    """Hand a row to the writer from whichever thread made the call."""
    loop = _loop
    if loop is None or loop.is_closed():
        return
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        _enqueue(row)
    else:
        with contextlib.suppress(RuntimeError):  # the loop closed between the check and here
            loop.call_soon_threadsafe(_enqueue, row)


_INSERT = """
    INSERT INTO app.external_calls
        (id, at, service, host, method, path, status, ok, error, duration_ms, source)
    VALUES (:id, :at, :service, :host, :method, :path, :status, :ok, :error, :duration_ms,
            :source)
"""


async def _flush_later() -> None:
    # Loops while rows keep arriving: a row added during a write would otherwise wait for
    # the next outside call to start a timer, which after a burst may be never.
    global _sleeping
    while True:
        _sleeping = True
        try:
            await asyncio.sleep(_FLUSH_AFTER_SECONDS)
        finally:
            _sleeping = False
        await flush()
        with _lock:
            if not _pending:
                return


async def close() -> None:
    """Land everything and unwire, for a process shutting down: a write already under way is
    awaited, not canceled (its rows have left the buffer), then the rest is written."""
    task = _flush_task
    if task is not None and not task.done():
        if _sleeping:
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
    await flush()
    reset()


async def flush() -> None:
    """Write every buffered row now (the batch timer, tests, shutdown)."""
    global _dropped
    with _lock:
        rows = list(_pending)
        _pending.clear()
        dropped, _dropped = _dropped, 0
    if dropped:
        log.warning("external_calls.dropped", rows=dropped)
    if not rows or _maker is None:
        return
    try:
        async with asyncio.timeout(_WRITE_TIMEOUT_SECONDS):
            async with scoped_session(_maker, _CTX) as session:
                await session.execute(text(_INSERT), rows)
    except Exception:  # noqa: BLE001 - narration must never break the call it narrates
        log.warning("external_calls.write_failed", rows=len(rows), exc_info=True)


def install() -> None:
    """Wrap httpx's two `send`s once per process. Every request, stream and redirect chain an
    httpx client makes passes through `send`, so this one seam sees all of them."""
    global _installed
    if _installed:
        return
    _installed = True
    async_send = httpx.AsyncClient.send
    sync_send = httpx.Client.send

    async def send_async(
        self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        service = _service_of(self, request)
        if service is None:
            return await async_send(self, request, **kwargs)
        started, clock = datetime.now(tz=UTC), time.monotonic()
        try:
            response = await async_send(self, request, **kwargs)
        except BaseException as exc:
            _record(_row(request, service, started, time.monotonic() - clock, None, _err(exc)))
            raise
        elapsed = time.monotonic() - clock
        _record(_row(request, service, started, elapsed, response.status_code, ""))
        return response

    def send_sync(self: httpx.Client, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        service = _service_of(self, request)
        if service is None:
            return sync_send(self, request, **kwargs)
        started, clock = datetime.now(tz=UTC), time.monotonic()
        try:
            response = sync_send(self, request, **kwargs)
        except BaseException as exc:
            _record(_row(request, service, started, time.monotonic() - clock, None, _err(exc)))
            raise
        elapsed = time.monotonic() - clock
        _record(_row(request, service, started, elapsed, response.status_code, ""))
        return response

    httpx.AsyncClient.send = send_async  # type: ignore[method-assign]
    httpx.Client.send = send_sync  # type: ignore[method-assign]


def _err(exc: BaseException) -> str:
    # The class only: an httpx error's message carries the full URL, query string and all.
    return "cancelled" if isinstance(exc, asyncio.CancelledError) else type(exc).__name__


async def prune(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    now: datetime | None = None,
) -> int:
    """Delete rows past RETENTION; returns how many."""
    moment = now or datetime.now(tz=UTC)
    async with scoped_session(maker, ctx) as session:
        result = await session.execute(
            text("DELETE FROM app.external_calls WHERE at < :cut"),
            {"cut": moment - RETENTION},
        )
    return int(getattr(result, "rowcount", 0) or 0)


async def summary(
    session: AsyncSession,
    *,
    hours: int,
    service: str = "",
    limit: int = 50,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The window's calls per service (how each ended, a status or an error class, and their
    timings), per service per UTC day, and the newest `limit` rows; `service` narrows all
    three to one."""
    moment = now or datetime.now(tz=UTC)
    since = moment - timedelta(hours=hours)
    params: dict[str, Any] = {"since": since, "service": service, "limit": limit}
    where = "at >= :since AND (:service = '' OR service = :service)"
    by_service = (
        await session.execute(
            text(
                f"""
                WITH w AS (SELECT * FROM app.external_calls WHERE {where}),
                     st AS (
                         SELECT service, COALESCE(status::text, error) AS outcome, count(*) AS n
                         FROM w GROUP BY 1, 2
                     )
                SELECT service, count(*) AS calls, count(*) FILTER (WHERE NOT ok) AS failed,
                       round(avg(duration_ms))::int AS avg_ms, max(duration_ms) AS max_ms,
                       max(at) AS last_at,
                       (SELECT jsonb_object_agg(st.outcome, st.n) FROM st
                        WHERE st.service = w.service) AS outcomes
                FROM w GROUP BY service ORDER BY calls DESC, service
                """
            ),
            params,
        )
    ).mappings()
    by_day = (
        await session.execute(
            text(
                f"""
                SELECT (at AT TIME ZONE 'UTC')::date AS day, service, count(*) AS calls,
                       count(*) FILTER (WHERE NOT ok) AS failed
                FROM app.external_calls WHERE {where}
                GROUP BY 1, 2 ORDER BY 1 DESC, calls DESC
                """
            ),
            params,
        )
    ).mappings()
    recent = (
        await session.execute(
            text(
                f"""
                SELECT at, service, host, method, path, status, ok, error, duration_ms, source
                FROM app.external_calls WHERE {where} ORDER BY at DESC LIMIT :limit
                """
            ),
            params,
        )
    ).mappings()
    return {
        "since": since.isoformat(),
        "until": moment.isoformat(),
        "by_service": [
            {**r, "last_at": r["last_at"].isoformat(), "outcomes": dict(r["outcomes"])}
            for r in by_service
        ],
        "by_day": [{**r, "day": r["day"].isoformat()} for r in by_day],
        "recent": [{**r, "at": r["at"].isoformat()} for r in recent],
    }
