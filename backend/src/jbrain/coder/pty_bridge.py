"""`/api/coder/sessions/{sid}/pty`: the owner's terminal into a Coder sandbox
(CODER_SESSIONS_PLAN §5 C2).

Not a port of the retired jcode terminal, which opened its upstream with `max_size=None`: the relay
runs as the same user as model-written code, so anything in the sandbox can answer on port
7000. Here the upstream is opened with `max_size` 1 MiB and a bounded `max_queue`, a browser
frame over 1 MiB closes the socket, and at most 4 pty sockets are open per session. The
gateway enforces the same frame cap and a byte rate on its side, so the limit holds even if
this one regresses.

The upstream is the session's gateway on `coder_core`, authenticated with the relay secret
re-derived from the row's current generation; the row must be `running`. Owner-only and
Origin-gated like every cookie-authed socket.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any, Final, Protocol, cast

import structlog
import websockets
from fastapi import APIRouter, WebSocket

from jbrain.api.client_ip import device_key, from_internet
from jbrain.api.same_site import origin_allowed
from jbrain.api.session_cookie import session_token
from jbrain.api.ws_reauth import SocketAuth, run_until_revoked
from jbrain.auth import service
from jbrain.coder.registry import SID_RE, CoderRegistry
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

MAX_FRAME: Final = 1024 * 1024
MAX_QUEUE: Final = 16
MAX_PTYS: Final = 4
# Owner activity is what idle stop counts; typing in the terminal is activity, recorded at
# most this often so a keystroke is never a database write.
TOUCH_EVERY_S: Final = 300.0


class FrameTooLarge(Exception):
    pass


class _Browser(Protocol):
    async def receive(self) -> Any: ...
    async def send_bytes(self, data: bytes) -> None: ...
    async def send_text(self, data: str) -> None: ...


def ws_url(base: str) -> str:
    return base.replace("http://", "ws://", 1) + "/pty"


async def browser_to_upstream(browser: _Browser, upstream: Any, on_input: Any = None) -> None:
    """Keystrokes and pastes as binary, the resize control as text, each at most 1 MiB."""
    while True:
        message = await browser.receive()
        if message.get("type") == "websocket.disconnect":
            return
        data = message.get("bytes")
        if data is None:
            text = message.get("text")
            if text is None:
                continue
            data = text
        # The cap is in bytes: a text frame of 4-byte characters is four times its length.
        size = len(data) if isinstance(data, bytes) else len(data.encode())
        if size > MAX_FRAME:
            raise FrameTooLarge
        if on_input is not None:
            await on_input()
        await upstream.send(data)


async def upstream_to_browser(upstream: Any, browser: _Browser) -> None:
    async for message in upstream:
        if isinstance(message, bytes):
            await browser.send_bytes(message)
        else:
            await browser.send_text(message)


async def bridge(browser: _Browser, upstream: Any, on_input: Any = None) -> None:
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


class Toucher:
    def __init__(self, deps: CoderDeps, owner_id: str, sid: str) -> None:
        self._deps = deps
        self._ctx = owner_ctx(owner_id)
        self._sid = sid
        # None, not 0.0: the monotonic clock starts near zero on a freshly booted host,
        # which would throttle away the first touch.
        self._last: float | None = None

    async def __call__(self) -> None:
        now = time.monotonic()
        if self._last is not None and now - self._last < TOUCH_EVERY_S:
            return
        self._last = now
        try:
            await self._deps.repo.touch(self._ctx, self._sid)
        except Exception:  # noqa: BLE001 — activity is bookkeeping, never a reason to cut a pty
            log.warning("coder.pty_touch_failed", sid=self._sid, exc_info=True)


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
    except FrameTooLarge:
        code = 1009
    except Exception as exc:  # noqa: BLE001 — any upstream failure just ends the tab
        log.warning("coder.pty_failed", error=repr(exc))
        code = 1011
    with contextlib.suppress(Exception):
        await browser.close(code=code)


@router.websocket("/coder/sessions/{sid}/pty")
async def coder_pty(websocket: WebSocket, sid: str) -> None:
    """4403 on a foreign Origin, 4401 without an owner session, 4404 for an unknown or
    not-running session, 4429 past 4 open terminals, all before any upstream is opened."""
    settings = cast(Settings, websocket.app.state.settings)
    if not origin_allowed(websocket):
        await websocket.close(code=4403)
        return
    principal = await service.authenticate(
        websocket.app.state.auth_repo,
        session_token(websocket, settings),
        device=device_key(websocket),
        internet=from_internet(websocket),
    )
    if principal is None or principal.kind != "owner":
        await websocket.close(code=4401)
        return
    deps: CoderDeps | None = getattr(websocket.app.state, "coder_deps", None)
    if deps is None or not SID_RE.fullmatch(sid):
        await websocket.close(code=4404)
        return
    row = await deps.repo.get(owner_ctx(principal.id), sid)
    if row is None or row.state != "running":
        await websocket.close(code=4404)
        return
    try:
        url = ws_url(gateway_base(row.gateway_ip))
    except CoderRefused:
        await websocket.close(code=4404)
        return
    registry: CoderRegistry = deps.registry
    if registry.pty_open.get(sid, 0) >= MAX_PTYS:
        await websocket.close(code=4429)
        return
    registry.pty_open[sid] = registry.pty_open.get(sid, 0) + 1
    try:
        secret = deps.relay_key.secret(sid, row.relay_generation)
        toucher = Toucher(deps, row.owner_id, sid)
        await toucher()
        await websocket.accept()
        await run_until_revoked(
            websocket, SocketAuth(websocket, principal), _proxy(websocket, url, secret, toucher)
        )
    finally:
        left = registry.pty_open.get(sid, 1) - 1
        if left > 0:
            registry.pty_open[sid] = left
        else:
            registry.pty_open.pop(sid, None)
