"""The Coder Preview tab (CODER_SESSIONS_PLAN §5 C4): a session's dev server, framed in the PWA.

A preview runs sandbox-written JavaScript in the owner's browser, so it is served on a host of
its own, `<slug>-coder.<JCODE_PREVIEW_BASE_HOST>`, which Caddy's tunnel wildcard site rewrites
to `/__coder_preview/<slug><uri>` here (deploy/proxy-preview-conf.sh). Nothing on the owner's
origin ever serves it. The slug is fresh each time the owner turns the preview on, so a new
preview is a new origin with nothing stored, and an old slug reaches nothing.

The slug alone is not the credential. Turning it on mints a one-time enter token; the PWA
frames `/.jbrain-preview/enter?t=<token>` on the preview host, which swaps it for an HttpOnly
`__Host-` cookie on that host, checked on every request and never forwarded. The minting
session is re-checked every `RECHECK_S`, so signing out (or the session stopping) ends the
preview within that. A request whose `Sec-Fetch-Dest` is `document`, or a navigation with no
`Sec-Fetch-Dest`, gets 404: the page renders only inside the PWA's frame, under its sandbox
attribute and banner, never full-screen on the owner's domain.

Forwarding goes through the session's gateway `/preview/<port>` with the relay secret, with an
allowlist of request headers and `Accept-Encoding: identity`; the response is streamed raw
(never decoded here), capped at `RESPONSE_CAP`, and only an allowlist of its headers comes
back, under this module's own CSP and no-store caching (the previews cross Cloudflare, whose
edge would otherwise cache a `.js` by URL and serve it to anyone). State lives in this process,
as the desktop viewer's tickets do: an api restart turns every preview off.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Final, cast
from urllib.parse import unquote, urlsplit

import httpx
import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from jbrain.api import client_ip
from jbrain.api.client_ip import device_key, from_internet
from jbrain.api.deps import OwnerDep
from jbrain.api.same_site import origin_authority
from jbrain.api.session_cookie import session_token
from jbrain.auth import service
from jbrain.coder.registry import SID_RE
from jbrain.coder.sessions import RELAY_HEADER, CoderDeps, gateway_base, owner_ctx
from jbrain.config import Settings

router = APIRouter()
# The preview host's own routes, mounted at the root: Caddy rewrites every path there.
host_router = APIRouter()
log = structlog.get_logger()

PORTS: Final = range(5173, 5200)
HOST_LABEL: Final = "-coder"
COOKIE: Final = "__Host-coder_preview"
ENTER_PATH: Final = ".jbrain-preview/enter"
ENTER_TTL_S: Final = 60.0
RECHECK_S: Final = 30.0
# The relay's own request body cap; one over it is refused here before it is read.
BODY_CAP: Final = 1024 * 1024
RESPONSE_CAP: Final = 32 * 1024 * 1024
INGRESS: Final = "coder-preview"
# Gateway connections one session's preview may hold at once. The gateway closes a core
# connection past its cap (16) with no answer, and the relay, terminal and desktop sockets
# hold some of those for as long as they are open, so a page's parallel module loads wait
# here instead of starving them. A response holds its slot until it is sent.
CONNS_PER_SESSION: Final = 6
# A response longer than this is cut: the liveness checks run per request, so a dev server
# that trickles a body must not keep one flowing after the preview is off.
STREAM_S: Final = 120.0
# How long a request waits for one of those slots before it is answered without one.
SLOT_WAIT_S: Final = 10.0
# The gateway's and relay's own refusals on a probe: nothing to call "serving".
_NOT_SERVING: Final = frozenset({400, 401, 403, 429, 502})
_PROBE_TIMEOUT: Final = httpx.Timeout(3.0, connect=2.0)
_TIMEOUT: Final = httpx.Timeout(35.0, connect=5.0)
_SLUG_RE = re.compile(r"[0-9a-f]{16}")
_BASE_RE = re.compile(r"[A-Za-z0-9.-]+")
_METHODS: Final = ("GET", "HEAD", "POST")
_STATE_ATTR = "coder_previews"

# What of the browser's request a dev server may see. Everything else (cookies, credentials,
# the owner's Referer, client hints, Cloudflare's headers) stays here.
_FORWARD: Final = frozenset(
    {
        "accept",
        "accept-language",
        "cache-control",
        "content-type",
        "if-modified-since",
        "if-none-match",
        "pragma",
        "range",
        "x-requested-with",
    }
)
# What of the dev server's answer reaches the browser. Content-Encoding passes because the
# body is relayed raw: a dev server that ignores `identity` still renders, and it is the
# browser, never the api, that inflates it. Set-Cookie, Clear-Site-Data, Report-To, NEL,
# Alt-Svc and any CSP of the sandbox's own are dropped by not being here.
_PASS_BACK: Final = frozenset(
    {
        "content-type",
        "content-length",
        "content-encoding",
        "vary",
        "content-range",
        "accept-ranges",
    }
)
_NO_STORE: Final = {
    "Cache-Control": "private, no-store",
    "CDN-Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    # No other page, same-site ones included, may pull a preview file in as a subresource.
    "Cross-Origin-Resource-Policy": "same-origin",
}
# The ASGI server already decoded the path once; a `%2f`/`%5c` still present was
# double-encoded, and a dev server may decode it into a separator never seen here.
_ENCODED_SEPARATOR = re.compile(r"%(2f|5c)", re.IGNORECASE)
_UNSAFE_CHAR = re.compile(r"[\x00-\x20\x7f?#]")
_MAX_DECODE_ROUNDS: Final = 4


@dataclass
class Preview:
    sid: str
    owner_id: str
    slug: str
    port: int
    # The PWA origin that turned it on: the only one allowed to frame the page.
    frame_origin: str
    token: str
    device: str | None
    # Whether the minting request came from the internet, as SocketAuth keeps it.
    via_internet: bool
    enter_digest: str | None
    enter_expires: float
    cookie_digest: str | None = None
    checked_at: float = 0.0


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Previews:
    """The previews turned on in this process, by sid and by slug. Only digests of the enter
    token and the cookie are kept."""

    def __init__(self) -> None:
        self.by_sid: dict[str, Preview] = {}
        self._gates: dict[str, asyncio.Semaphore] = {}

    def gate(self, sid: str) -> asyncio.Semaphore:
        """The session's share of gateway connections, for probes and page loads alike."""
        return self._gates.setdefault(sid, asyncio.Semaphore(CONNS_PER_SESSION))

    def current(self, preview: Preview) -> bool:
        return self.by_sid.get(preview.sid) is preview

    def turn_on(
        self,
        sid: str,
        owner_id: str,
        port: int,
        frame_origin: str,
        token: str,
        device: str | None,
        via_internet: bool,
    ) -> tuple[Preview, str]:
        """A new slug and enter token every time: turning it on again (another port, a
        reload) is a fresh origin, and the old one stops answering at once."""
        enter = secrets.token_urlsafe(32)
        preview = Preview(
            sid=sid,
            owner_id=owner_id,
            slug=secrets.token_hex(8),
            port=port,
            frame_origin=frame_origin,
            token=token,
            device=device,
            via_internet=via_internet,
            enter_digest=_digest(enter),
            enter_expires=time.monotonic() + ENTER_TTL_S,
            checked_at=time.monotonic(),
        )
        self.by_sid[sid] = preview
        # A fresh origin starts with fresh slots; requests in flight keep the old gate.
        self._gates.pop(sid, None)
        return preview, enter

    def turn_off(self, sid: str) -> bool:
        self._gates.pop(sid, None)
        return self.by_sid.pop(sid, None) is not None

    def by_slug(self, slug: str) -> Preview | None:
        for preview in self.by_sid.values():
            if hmac.compare_digest(preview.slug, slug):
                return preview
        return None

    def enter(self, preview: Preview, token: str) -> str | None:
        """The cookie for a valid, unspent, unexpired enter token; None otherwise."""
        if (
            preview.enter_digest is None
            or not 0 < len(token) <= 64
            or time.monotonic() >= preview.enter_expires
            or not hmac.compare_digest(preview.enter_digest, _digest(token))
        ):
            return None
        cookie = secrets.token_urlsafe(32)
        preview.enter_digest = None
        preview.cookie_digest = _digest(cookie)
        return cookie


def previews_of(app: Any) -> Previews:
    found = getattr(app.state, _STATE_ATTR, None)
    if found is None:
        found = Previews()
        setattr(app.state, _STATE_ATTR, found)
    return cast(Previews, found)


def base_host(settings: Settings) -> str:
    """The zone previews hang under, or "" when this box renders no tunnel wildcard site (the
    same test deploy/proxy-preview-conf.sh makes)."""
    base = settings.jcode_preview_base_host.strip().lower()
    tunnel = settings.site_addr.strip().startswith("http://")
    return base if tunnel and _BASE_RE.fullmatch(base) else ""


def preview_host(slug: str, base: str) -> str:
    return f"{slug}{HOST_LABEL}.{base}"


def path_is_contained(path: str) -> bool:
    """False for any path that could step out of the port's prefix upstream: a dot segment
    (also as `..;`), a backslash, a control character or space, a `?`/`#` (decoded, it would
    split the upstream URL), or an encoded separator, at every decoding depth."""
    for _ in range(_MAX_DECODE_ROUNDS):
        if "\\" in path or _ENCODED_SEPARATOR.search(path) or _UNSAFE_CHAR.search(path):
            return False
        if any(seg.split(";", 1)[0] in (".", "..") for seg in path.split("/")):
            return False
        decoded = unquote(path)
        if decoded == path:
            return True
        path = decoded
    return False


def csp(host: str, frame_origin: str) -> str:
    """The page's policy, replacing any of the sandbox's. Dev servers inject inline scripts
    and styles, so those are allowed; what keeps data on the box is `connect-src`, `img-src`
    and `form-action`, which inline script cannot loosen."""
    return "; ".join(
        (
            "sandbox allow-scripts allow-same-origin allow-forms",
            "default-src 'self'",
            "script-src 'self' 'unsafe-inline'",
            "style-src 'self' 'unsafe-inline'",
            f"connect-src 'self' wss://{host}",
            "img-src 'self' data: blob:",
            "font-src 'self' data:",
            "media-src 'self' blob:",
            "worker-src 'none'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            f"frame-ancestors {frame_origin}",
        )
    )


def _not_found() -> Response:
    return Response("not found", status_code=404, headers=_NO_STORE)


_NOTICES: Final = {
    "off": "This preview is off. Turn it on again from the bar above.",
    "refused": (
        "This browser refused the preview's sign-in cookie, so the page can't be shown here."
    ),
}


def _notice(kind: str, frame_origin: str | None = None) -> Response:
    """What the frame shows in place of the page when it cannot have one (the plan's "the
    Preview tab says so"): fixed words, no script, nothing from the sandbox."""
    page = (
        '<!doctype html><meta charset="utf-8"><body style="font:14px system-ui;'
        f'color:#555;margin:24px">{_NOTICES[kind]}</body>'
    )
    policy = "default-src 'none'; style-src 'unsafe-inline'"
    if frame_origin is not None:
        policy += f"; frame-ancestors {frame_origin}"
    headers = {**_NO_STORE, "Content-Security-Policy": policy}
    return Response(page, status_code=404, media_type="text/html", headers=headers)


def _framed_page(request: Request) -> bool:
    return request.headers.get("sec-fetch-dest", "").strip().lower() == "iframe"


def _deps(app: Any) -> CoderDeps | None:
    deps = getattr(app.state, "coder_deps", None)
    return deps if isinstance(deps, CoderDeps) else None


# --- the owner's routes ---------------------------------------------------------------------


class TurnOnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    port: int


async def _running_row(deps: CoderDeps, owner_id: str, sid: str) -> Any:
    if not SID_RE.fullmatch(sid):
        raise HTTPException(status_code=404, detail="no such Coder session")
    row = await deps.repo.get(owner_ctx(owner_id), sid)
    if row is None:
        raise HTTPException(status_code=404, detail="no such Coder session")
    if row.state != "running" or row.gateway_ip is None:
        raise HTTPException(status_code=409, detail="the session is not running")
    return row


async def _listening(deps: CoderDeps, previews: Previews, row: Any) -> list[int]:
    """The preview ports something answers on: a HEAD to each through the gateway, where a
    502 is the relay finding nothing listening."""
    base = gateway_base(row.gateway_ip)
    secret = deps.relay_key.secret(row.sid, row.relay_generation)
    headers = {RELAY_HEADER: secret, "Accept-Encoding": "identity"}

    gate = previews.gate(row.sid)

    async def probe(client: httpx.AsyncClient, port: int) -> int | None:
        if not await _take(gate):
            return None
        try:
            resp = await client.head(f"{base}/preview/{port}/", headers=headers)
        except httpx.HTTPError:
            return None
        finally:
            gate.release()
        return None if resp.status_code in _NOT_SERVING else port

    async with deps.gateway_client(timeout=_PROBE_TIMEOUT) as client:
        found = await asyncio.gather(*(probe(client, port) for port in PORTS))
    return [port for port in found if port is not None]


async def _take(gate: asyncio.Semaphore) -> bool:
    """One of the session's slots, or False once SLOT_WAIT_S has passed without one."""
    try:
        async with asyncio.timeout(SLOT_WAIT_S):
            await gate.acquire()
    except TimeoutError:
        return False
    return True


def _state(preview: Preview | None) -> dict[str, Any]:
    return {"on": preview is not None, "port": preview.port if preview else None}


@router.get("/coder/sessions/{sid}/preview")
async def preview_state(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    """Whether the preview is on, and which ports something is serving on now."""
    deps = _deps(request.app)
    if deps is None:
        raise HTTPException(status_code=503, detail="Coder is not available on this box")
    settings = cast(Settings, request.app.state.settings)
    row = await _running_row(deps, owner.id, sid)
    preview = previews_of(request.app).by_sid.get(sid)
    return {
        **_state(preview),
        "available": bool(base_host(settings)),
        "listening": await _listening(deps, previews_of(request.app), row),
    }


@router.post("/coder/sessions/{sid}/preview")
async def turn_on(request: Request, owner: OwnerDep, sid: str, body: TurnOnBody) -> dict[str, Any]:
    """Turn the preview on (or onto another port): a fresh host and the address the PWA
    frames to sign it in. Only the PWA origin that asked may frame it."""
    deps = _deps(request.app)
    if deps is None:
        raise HTTPException(status_code=503, detail="Coder is not available on this box")
    settings = cast(Settings, request.app.state.settings)
    base = base_host(settings)
    if not base:
        raise HTTPException(
            status_code=409,
            detail="This box has no preview address (JCODE_PREVIEW_BASE_HOST, tunnel mode).",
        )
    if body.port not in PORTS:
        raise HTTPException(status_code=422, detail="a preview port is 5173-5199")
    origin = request.headers.get("origin", "")
    authority = origin_authority(origin)
    if authority is None or not origin.startswith("https://"):
        raise HTTPException(status_code=400, detail="turn the preview on from the app")
    token = session_token(request, settings)
    if not token:
        raise HTTPException(status_code=401, detail="the preview needs a signed-in session")
    await _running_row(deps, owner.id, sid)
    preview, enter = previews_of(request.app).turn_on(
        sid,
        owner.id,
        body.port,
        f"https://{authority}",
        token,
        device_key(request),
        from_internet(request),
    )
    log.info("coder.preview_on", sid=sid, port=body.port)
    host = preview_host(preview.slug, base)
    return {
        **_state(preview),
        "host": host,
        "enter_url": f"https://{host}/{ENTER_PATH}?t={enter}",
    }


@router.delete("/coder/sessions/{sid}/preview")
async def turn_off(request: Request, owner: OwnerDep, sid: str) -> dict[str, Any]:
    preview = previews_of(request.app).by_sid.get(sid)
    if preview is not None and preview.owner_id == owner.id:
        previews_of(request.app).turn_off(sid)
        log.info("coder.preview_off", sid=sid, reason="owner")
    return _state(None)


# --- the preview host ----------------------------------------------------------------------


def _frame_only(request: Request) -> bool:
    """Only a framed load or a subresource: never a top-level page on the owner's domain."""
    dest = request.headers.get("sec-fetch-dest")
    if dest is None:
        return request.headers.get("sec-fetch-mode", "").lower() != "navigate"
    return dest.strip().lower() != "document"


async def _still_owners(app: Any, preview: Preview) -> bool:
    """Re-check, at most every RECHECK_S, that the minting session still signs in as the
    owner and the sandbox still runs; a failure turns the preview off."""
    now = time.monotonic()
    if now - preview.checked_at < RECHECK_S:
        return True
    preview.checked_at = now
    deps = _deps(app)
    ok = False
    try:
        who = await service.authenticate(
            app.state.auth_repo,
            preview.token,
            device=preview.device,
            internet=preview.via_internet,
            touch=False,
        )
        if who is not None and who.id == preview.owner_id and deps is not None:
            row = await deps.repo.get(owner_ctx(preview.owner_id), preview.sid)
            ok = row is not None and row.state == "running"
    except Exception as exc:  # noqa: BLE001 — unverifiable is refused, not retried here
        log.warning("coder.preview_recheck_failed", sid=preview.sid, error=repr(exc))
    if not ok:
        previews_of(app).turn_off(preview.sid)
        log.info("coder.preview_off", sid=preview.sid, reason="recheck")
    return ok


def _enter(request: Request, preview: Preview, host: str) -> Response:
    # The method first: a HEAD or a prefetch must not spend the frame's one sign-in.
    if request.method != "GET":
        return _not_found()
    cookie = previews_of(request.app).enter(preview, request.query_params.get("t", ""))
    if cookie is None:
        return _not_found()
    headers = {
        **_NO_STORE,
        "Location": "/",
        # The slug is new each time, so this origin has nothing stored; said anyway, so a
        # reused slug could never inherit a page's storage.
        "Clear-Site-Data": '"storage"',
        "Set-Cookie": (f"{COOKIE}={cookie}; Path=/; Secure; HttpOnly; SameSite=None; Partitioned"),
        "Content-Security-Policy": csp(host, preview.frame_origin),
    }
    return Response(status_code=303, headers=headers)


def _location(value: str, host: str) -> str | None:
    """A redirect that stays on the preview host, as a path; None for anywhere else. A dev
    server names itself `localhost`, so that host is read as this one."""
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
    except ValueError:  # an unbalanced `[`: httpx takes it, urlsplit does not
        return None
    if parts.scheme or parts.netloc:
        if parts.scheme not in ("http", "https"):
            return None
        if parts.netloc.lower() != host and hostname not in ("localhost", "127.0.0.1"):
            return None
        value = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    return value


def _response_headers(resp: httpx.Response, host: str, preview: Preview) -> dict[str, str]:
    out = {k: v for k, v in resp.headers.items() if k.lower() in _PASS_BACK}
    location = resp.headers.get("location")
    if location is not None:
        kept = _location(location, host)
        if kept is not None:
            out["Location"] = kept
    out.update(_NO_STORE)
    out["Content-Security-Policy"] = csp(host, preview.frame_origin)
    return out


async def _body(request: Request) -> bytes | None:
    length = request.headers.get("content-length")
    if request.method != "POST":
        return b""
    if length is None or not length.isdigit() or int(length) > BODY_CAP:
        return None
    # The server holds a body to its Content-Length, so this is at most BODY_CAP.
    return await request.body()


@host_router.api_route("/__coder_preview/{slug}", methods=list(_METHODS))
@host_router.api_route("/__coder_preview/{slug}/{path:path}", methods=list(_METHODS))
async def serve(request: Request, slug: str, path: str = "") -> Response:
    settings = cast(Settings, request.app.state.settings)
    base = base_host(settings)
    if (
        not base
        or not _SLUG_RE.fullmatch(slug)
        or not client_ip.through_caddy(request)
        or request.headers.get("x-jbrain-ingress") != INGRESS
    ):
        return _not_found()
    preview = previews_of(request.app).by_slug(slug)
    host = preview_host(slug, base)
    if request.headers.get("host", "").lower() != host:
        return _not_found()
    if "service-worker" in request.headers or not _frame_only(request):
        return _not_found()
    if preview is None:
        return _notice("off") if _framed_page(request) else _not_found()
    if path == ENTER_PATH:
        return _enter(request, preview, host)
    cookie = request.cookies.get(COOKIE, "")
    if not cookie and preview.cookie_digest is not None and _framed_page(request):
        # Signed in a moment ago, yet the frame's load after the redirect carries no cookie.
        return _notice("refused", preview.frame_origin)
    if (
        preview.cookie_digest is None
        or not cookie
        or not hmac.compare_digest(preview.cookie_digest, _digest(cookie))
    ):
        return _not_found()
    if not await _still_owners(request.app, preview):
        return _notice("off") if _framed_page(request) else _not_found()
    if not path_is_contained(path):
        return _not_found()
    body = await _body(request)
    if body is None:
        return Response("request too large", status_code=413, headers=_NO_STORE)
    deps = _deps(request.app)
    if deps is None:
        return _not_found()
    row = await deps.repo.get(owner_ctx(preview.owner_id), preview.sid)
    if row is None or row.state != "running" or row.gateway_ip is None:
        return _not_found()
    return await _forward(request, deps, row, preview, host, path, body)


async def _forward(
    request: Request,
    deps: CoderDeps,
    row: Any,
    preview: Preview,
    host: str,
    path: str,
    body: bytes,
) -> Response:
    headers = {k: v for k, v in request.headers.items() if k.lower() in _FORWARD}
    headers[RELAY_HEADER] = deps.relay_key.secret(row.sid, row.relay_generation)
    headers["Accept-Encoding"] = "identity"
    if "origin" in request.headers:
        headers["Origin"] = f"http://localhost:{preview.port}"
    target = f"{gateway_base(row.gateway_ip)}/preview/{preview.port}/{path}"
    query = request.url.query
    if query:
        target += f"?{query}"
    previews = previews_of(request.app)
    gate = previews.gate(preview.sid)
    if not await _take(gate):
        return Response("the preview is busy", status_code=503, headers=_NO_STORE)
    client: httpx.AsyncClient | None = None
    upstream: httpx.Response | None = None
    try:
        client = deps.gateway_client(timeout=_TIMEOUT)
        upstream = await client.send(
            client.build_request(request.method, target, headers=headers, content=body),
            stream=True,
        )
        answer = _response_headers(upstream, host, preview)
    # httpx parses a redirect's Location even when not following it, so a sandbox can
    # answer with one it refuses (InvalidURL): that is the dev server failing, not the api.
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        await _close(gate, upstream, client)
        log.warning("coder.preview_failed", sid=preview.sid, error=type(exc).__name__)
        return Response("the preview did not answer", status_code=502, headers=_NO_STORE)
    except BaseException:
        await _close(gate, upstream, client)
        raise
    live = upstream

    async def relay() -> AsyncIterator[bytes]:
        sent = 0
        deadline = time.monotonic() + STREAM_S
        try:
            async for chunk in live.aiter_raw():
                sent += len(chunk)
                if sent > RESPONSE_CAP:
                    log.warning("coder.preview_over_cap", sid=preview.sid)
                    return
                if not previews.current(preview) or time.monotonic() >= deadline:
                    return
                yield chunk
        except httpx.HTTPError:
            return
        finally:
            await live.aclose()

    async def done() -> None:
        await _close(gate, live, client)

    return _Relayed(relay(), done, status_code=live.status_code, headers=answer)


async def _close(
    gate: asyncio.Semaphore, upstream: httpx.Response | None, client: httpx.AsyncClient | None
) -> None:
    """The slot back first, whatever closing the connection then does."""
    gate.release()
    try:
        if upstream is not None:
            await upstream.aclose()
    finally:
        if client is not None:
            await client.aclose()


class _Relayed(StreamingResponse):
    """A streamed preview answer that gives its gateway slot back however it ends: sent,
    cut off, or the browser gone before the body began (when the body's own `finally`
    never runs)."""

    def __init__(self, body: AsyncIterator[bytes], done: Any, **kw: Any) -> None:
        super().__init__(body, **kw)
        self._done = done

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._done()
