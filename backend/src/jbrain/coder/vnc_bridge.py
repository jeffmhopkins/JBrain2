"""The owner's live view of a Coder session's desktop (CODER_SESSIONS_PLAN §5 C6b).

`POST /api/coder/sessions/{sid}/vnc-ticket` mints a one-time ticket, and
`/api/coder/sessions/{sid}/vnc` is the WebSocket the viewer redeems it on. The viewer is
noVNC parsing a stream the sandbox writes, so the PWA runs it in a sandboxed frame with an
opaque origin (`frontend/coder-vnc.html`): the frame holds none of the owner's cookies, its
handshake carries `Origin: null`, and nothing here reads a cookie off it. The ticket is
what stands in for the cookie: minted by the owner's own session, bound to one sid and to
the session token and device that minted it, good for `TICKET_TTL_S`, redeemed once as the
socket's first message (never in a URL, so no proxy log holds it). The socket then
re-checks that minting session every 30 s like any cookie-authed socket, and ends when it
is revoked.

The upstream is the session's gateway `/vnc` on `coder_core` (a desktop session's only),
with the relay secret, opened with a bounded `max_size` and `max_queue`; browser frames
must be binary and under the same cap, and at most `MAX_VNCS` viewers are open per session.
The gateway holds its own frame cap, socket cap and byte and frame budget beside these.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any, Final, Protocol, cast

import structlog
import websockets
from fastapi import APIRouter, HTTPException, Request, WebSocket

from jbrain.api.client_ip import device_key, from_internet
from jbrain.api.deps import OwnerDep
from jbrain.api.same_site import origin_allowed
from jbrain.api.session_cookie import session_token
from jbrain.api.ws_reauth import SocketAuth, run_until_revoked
from jbrain.auth import service
from jbrain.auth.service import PrincipalInfo
from jbrain.coder.pty_bridge import Toucher
from jbrain.coder.registry import SID_RE
from jbrain.coder.sessions import (
    RELAY_HEADER,
    CoderDeps,
    CoderRefused,
    gateway_base,
    owner_ctx,
)
from jbrain.config import Settings

router = APIRouter()
log = structlog.get_logger()

TICKET_TTL_S: Final = 30.0
# Outstanding tickets per session: a viewer reloaded in a loop cannot grow the store.
MAX_TICKETS: Final = 8
TICKET_CHARS: Final = 64
FIRST_MESSAGE_S: Final = 5.0
# Sockets accepted but not yet signed in, for the whole process: the accept comes before the
# ticket, so this is what bounds strangers holding sockets open on the public site.
MAX_PENDING: Final = 8
# The gateway's `/vnc` frame cap: the relay frames each read of at most 64 KiB.
MAX_FRAME: Final = 256 * 1024
MAX_QUEUE: Final = 16
MAX_VNCS: Final = 2

_TICKETS_ATTR = "coder_vnc_tickets"
_OPEN_ATTR = "coder_vnc_open"
_PENDING_ATTR = "coder_vnc_pending"


@dataclass(frozen=True)
class Ticket:
    sid: str
    owner_id: str
    token: str
    device: str | None
    expires: float


class Tickets:
    """Kept by the SHA-256 of the ticket, so the store never holds a redeemable value."""

    def __init__(self) -> None:
        self._by_digest: dict[str, Ticket] = {}

    def mint(self, sid: str, owner_id: str, token: str, device: str | None) -> str:
        now = time.monotonic()
        self._by_digest = {d: t for d, t in self._by_digest.items() if t.expires > now}
        mine = [d for d, t in self._by_digest.items() if t.sid == sid]
        for stale in mine[: max(len(mine) - MAX_TICKETS + 1, 0)]:
            del self._by_digest[stale]
        ticket = secrets.token_urlsafe(32)
        self._by_digest[_digest(ticket)] = Ticket(sid, owner_id, token, device, now + TICKET_TTL_S)
        return ticket

    def redeem(self, ticket: str, sid: str) -> Ticket | None:
        if not 0 < len(ticket) <= TICKET_CHARS:
            return None
        found = self._by_digest.pop(_digest(ticket), None)
        if found is None or found.sid != sid or found.expires <= time.monotonic():
            return None
        return found


def _digest(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


def tickets_of(app: Any) -> Tickets:
    tickets = getattr(app.state, _TICKETS_ATTR, None)
    if tickets is None:
        tickets = Tickets()
        setattr(app.state, _TICKETS_ATTR, tickets)
    return cast(Tickets, tickets)


def _open_of(app: Any) -> dict[str, int]:
    counts = getattr(app.state, _OPEN_ATTR, None)
    if counts is None:
        counts = {}
        setattr(app.state, _OPEN_ATTR, counts)
    return cast(dict[str, int], counts)


class FrameRefused(Exception):
    def __init__(self, code: int) -> None:
        self.code = code


class _Browser(Protocol):
    async def receive(self) -> Any: ...
    async def send_bytes(self, data: bytes) -> None: ...


async def browser_to_upstream(browser: _Browser, upstream: Any, on_input: Any) -> None:
    """VNC is bytes: a text frame is not the viewer talking, and ends the socket."""
    while True:
        message = await browser.receive()
        if message.get("type") == "websocket.disconnect":
            return
        data = message.get("bytes")
        if data is None:
            if message.get("text") is None:
                continue
            raise FrameRefused(1003)
        if len(data) > MAX_FRAME:
            raise FrameRefused(1009)
        await on_input()
        await upstream.send(data)


async def upstream_to_browser(upstream: Any, browser: _Browser) -> None:
    async for message in upstream:
        if not isinstance(message, bytes):
            raise FrameRefused(1003)
        await browser.send_bytes(message)


async def bridge(browser: _Browser, upstream: Any, on_input: Any) -> None:
    pumps = {
        asyncio.ensure_future(browser_to_upstream(browser, upstream, on_input)),
        asyncio.ensure_future(upstream_to_browser(upstream, browser)),
    }
    try:
        done, _ = await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in pumps:
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*pumps, return_exceptions=True)
    for task in done:
        task.result()


class TicketAuth(SocketAuth):
    """`SocketAuth` re-checking the session that minted the ticket: the viewer's own
    handshake has no cookie to re-check."""

    def __init__(self, websocket: WebSocket, principal: PrincipalInfo, ticket: Ticket) -> None:
        super().__init__(websocket, principal)
        self._token = ticket.token
        self._device = ticket.device


async def _proxy(browser: WebSocket, url: str, secret: str, on_input: Toucher) -> None:
    code = 1000
    try:
        async with websockets.connect(
            url,
            additional_headers={RELAY_HEADER: secret},
            max_size=MAX_FRAME,
            max_queue=MAX_QUEUE,
            open_timeout=10,
        ) as upstream:
            await bridge(browser, upstream, on_input)
    except FrameRefused as exc:
        code = exc.code
    except Exception as exc:  # noqa: BLE001 — any upstream failure just ends the view
        log.warning("coder.vnc_failed", error=repr(exc))
        code = 1011
    with contextlib.suppress(Exception):
        await browser.close(code=code)


async def _desktop_row(deps: CoderDeps, owner_id: str, sid: str) -> Any:
    row = await deps.repo.get(owner_ctx(owner_id), sid)
    if row is None or row.state != "running" or not row.desktop:
        return None
    return row


@router.post("/coder/sessions/{sid}/vnc-ticket")
async def vnc_ticket(request: Request, owner: OwnerDep, sid: str) -> dict[str, str]:
    """A ticket for one viewer socket, for a running session with the desktop on."""
    deps: CoderDeps | None = getattr(request.app.state, "coder_deps", None)
    if deps is None or not SID_RE.fullmatch(sid):
        raise HTTPException(status_code=404, detail="no such Coder session")
    if await _desktop_row(deps, owner.id, sid) is None:
        raise HTTPException(status_code=409, detail="the session is not running a desktop")
    settings = cast(Settings, request.app.state.settings)
    token = session_token(request, settings)
    if not token:
        # Signed in some other way than the session cookie: nothing the socket could re-check.
        raise HTTPException(status_code=401, detail="the viewer needs a signed-in session")
    ticket = tickets_of(request.app).mint(sid, owner.id, token, device_key(request))
    return {"ticket": ticket}


async def _first_message(websocket: WebSocket) -> str | None:
    """The ticket the viewer sent, "" for anything else, None once it has hung up."""
    try:
        message = await asyncio.wait_for(websocket.receive(), FIRST_MESSAGE_S)
    except TimeoutError:
        return ""
    if message.get("type") == "websocket.disconnect":
        return None
    text = message.get("text")
    return text if isinstance(text, str) else ""


async def _signed_in(websocket: WebSocket) -> str | None:
    """Accept, then wait for the first message under the pending cap; None when there is
    nothing left to answer (closed past the cap, or the viewer hung up)."""
    state = websocket.app.state
    pending = cast(int, getattr(state, _PENDING_ATTR, 0))
    if pending >= MAX_PENDING:
        await websocket.close(code=4429)
        return None
    setattr(state, _PENDING_ATTR, pending + 1)
    try:
        await websocket.accept()
        return await _first_message(websocket)
    finally:
        setattr(state, _PENDING_ATTR, cast(int, getattr(state, _PENDING_ATTR)) - 1)


@router.websocket("/coder/sessions/{sid}/vnc")
async def coder_vnc(websocket: WebSocket, sid: str) -> None:
    """4403 on a foreign Origin, 4429 past `MAX_PENDING` sockets waiting to sign in; after
    the accept, 4401 without a good ticket as the first message or once its session no
    longer authenticates as the owner who minted it, 4404 for a session that is not
    running with the desktop, 4429 past `MAX_VNCS` viewers, all before any upstream is
    opened."""
    # The viewer's frame is opaque, so its Origin is "null"; a real foreign Origin is a
    # page that has no business here, ticket or not.
    if websocket.headers.get("origin") != "null" and not origin_allowed(websocket):
        await websocket.close(code=4403)
        return
    first = await _signed_in(websocket)
    if first is None:
        return
    ticket = tickets_of(websocket.app).redeem(first, sid)
    principal = None
    if ticket is not None and ticket.device == device_key(websocket):
        principal = await service.authenticate(
            websocket.app.state.auth_repo,
            ticket.token,
            device=ticket.device,
            internet=from_internet(websocket),
        )
    if (
        ticket is None
        or principal is None
        or principal.kind != "owner"
        or principal.id != ticket.owner_id
    ):
        await websocket.close(code=4401)
        return
    deps: CoderDeps | None = getattr(websocket.app.state, "coder_deps", None)
    row = None if deps is None else await _desktop_row(deps, principal.id, sid)
    if deps is None or row is None:
        await websocket.close(code=4404)
        return
    try:
        url = gateway_base(row.gateway_ip).replace("http://", "ws://", 1) + "/vnc"
    except CoderRefused:
        await websocket.close(code=4404)
        return
    counts = _open_of(websocket.app)
    if counts.get(sid, 0) >= MAX_VNCS:
        await websocket.close(code=4429)
        return
    counts[sid] = counts.get(sid, 0) + 1
    try:
        secret = deps.relay_key.secret(sid, row.relay_generation)
        toucher = Toucher(deps, row.owner_id, sid)
        await toucher()
        await run_until_revoked(
            websocket,
            TicketAuth(websocket, principal, ticket),
            _proxy(websocket, url, secret, toucher),
        )
    finally:
        left = counts.get(sid, 1) - 1
        if left > 0:
            counts[sid] = left
        else:
            counts.pop(sid, None)
