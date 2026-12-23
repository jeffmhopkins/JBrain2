"""The owner app's way to the box from outside the home (docs/plans/OWNER_TUNNEL_PLAN.md §3.3).

A paired phone opens this WebSocket on the public site, through Cloudflare, and gets a pipe to
Caddy's owner site. The phone's TLS starts and ends inside that pipe, with the box's own CA on
one end and the phone's certificate on the other, so everything carried here is ciphertext to
Cloudflare and to this module.

The phone proves itself in the upgrade request, over a nonce it asked for just before, so nothing a
stranger sends is ever buffered. That only keeps strangers from using the box as a relay. It
protects nothing carried: whoever sits in the middle can write into the pipe once a real phone has
opened it, and reaches only what anything on the home network can, a TLS port that demands a
phone's certificate. Caddy sees the api's own address on these connections, which is on a container
network, so nothing that comes this way passes for home (`client_ip.from_home`).
"""

import asyncio
import contextlib
import hashlib
import hmac
import secrets
import time
from typing import Any, cast

import structlog
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel

from jbrain.api import client_ip
from jbrain.api.ws_reauth import MAX_CHECK_FAILURES, REAUTH_INTERVAL_S
from jbrain.config import Settings
from jbrain.locations.ratelimit import TokenBucket
from jbrain.owner_tunnel import enrollment, keys
from jbrain.owner_tunnel.devices import OwnerDeviceInfo, OwnerDeviceRepo
from jbrain.owner_tunnel.guard import OWNER_INGRESS, watching

log = structlog.get_logger(__name__)

router = APIRouter()

#: What the phone signs is this and the nonce. Its key also signs TLS handshakes and its own
#: certificate request, and the label's first byte is what keeps one from passing for another.
HELLO_LABEL = b"jbrain-tunnel hello\x00"
KEY_HEADER = "x-jbrain-tunnel-key"
NONCE_HEADER = "x-jbrain-tunnel-nonce"
SIG_HEADER = "x-jbrain-tunnel-sig"
#: Good for this long and once. A phone uses its own at once, over the same connection.
NONCE_S = 60.0
DIAL_TIMEOUT_S = 5.0
CHUNK = 64 * 1024
#: Open pipes one phone may hold: its proxy allows the page 64, and its services a few more.
MAX_PER_DEVICE = 96

REFUSED = 4403


class Nonces:
    """Nonces the box can tell for its own without remembering them, so asking for them costs it
    no memory. Only one a real phone has used is kept, until it would have run out anyway."""

    def __init__(self) -> None:
        self._secret = secrets.token_bytes(32)
        self._used: dict[bytes, float] = {}

    def _tag(self, head: bytes) -> bytes:
        return hmac.digest(self._secret, head, hashlib.sha256)

    def make(self) -> bytes:
        head = int(time.monotonic() * 1000).to_bytes(8) + secrets.token_bytes(16)
        return head + self._tag(head)

    def good(self, nonce: bytes) -> bool:
        head, tag = nonce[:24], nonce[24:]
        if not hmac.compare_digest(self._tag(head), tag):
            return False
        return time.monotonic() - int.from_bytes(head[:8]) / 1000 <= NONCE_S

    def spend(self, nonce: bytes) -> bool:
        """False if it was spent already."""
        now = time.monotonic()
        self._used = {n: at for n, at in self._used.items() if now - at <= NONCE_S}
        if nonce in self._used:
            return False
        self._used[nonce] = now
        return True


def _signer(ws: WebSocket, nonces: Nonces) -> tuple[str, bytes] | None:
    """The key hash of the phone that signed one of this box's nonces, and that nonce; None for
    anything malformed. The server caps the headers' size."""
    try:
        nonce, der, sig = (
            enrollment.b64url_decode(ws.headers.get(name, ""))
            for name in (NONCE_HEADER, KEY_HEADER, SIG_HEADER)
        )
        if not nonces.good(nonce):
            return None
        key = serialization.load_der_public_key(der)
        if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp384r1":
            return None
        key.verify(sig, HELLO_LABEL + nonce, ec.ECDSA(hashes.SHA384()))
    except (ValueError, InvalidSignature, UnsupportedAlgorithm):
        return None
    return keys.public_key_sha256(key), nonce


async def _met(ws: WebSocket) -> tuple[str, OwnerDeviceInfo] | None:
    """The phone at the other end, if the owner has let it in."""
    repo = cast(OwnerDeviceRepo, ws.app.state.owner_device_repo)
    nonces = cast(Nonces, ws.app.state.owner_tunnel_nonces)
    signed = _signer(ws, nonces)
    if signed is None:
        return None
    key, nonce = signed
    device = await repo.touch_active(key, OWNER_INGRESS)
    if device is None or not device.confirmed or not nonces.spend(nonce):
        return None
    return key, device


async def _up(ws: WebSocket, writer: asyncio.StreamWriter, sent: list[int]) -> None:
    while (message := await ws.receive())["type"] != "websocket.disconnect":
        if data := message.get("bytes"):
            sent[0] += len(data)
            writer.write(data)
            await writer.drain()


async def _down(ws: WebSocket, reader: asyncio.StreamReader, sent: list[int]) -> None:
    while data := await reader.read(CHUNK):
        sent[1] += len(data)
        await ws.send_bytes(data)


async def _until_removed(app: Any, repo: OwnerDeviceRepo, key: str, device_id: str) -> None:
    """Returns once the phone may no longer come in, at once when the owner removes it."""
    interval = float(getattr(app.state, "ws_reauth_interval_s", REAUTH_INTERVAL_S))
    failures = 0
    with watching(app, device_id) as woken:
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(woken.wait(), interval)
            woken.clear()
            try:
                device = await repo.touch_active(key, OWNER_INGRESS)
            except Exception:  # noqa: BLE001 - a DB blip must not cut the owner off; a run must
                failures += 1
                if failures >= MAX_CHECK_FAILURES:
                    return
                continue
            failures = 0
            if device is None or not device.confirmed:
                return


async def _carry(ws: WebSocket, key: str, device: OwnerDeviceInfo) -> None:
    settings = cast(Settings, ws.app.state.settings)
    repo = cast(OwnerDeviceRepo, ws.app.state.owner_device_repo)
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(settings.owner_site_host, settings.owner_site_port),
            DIAL_TIMEOUT_S,
        )
    except OSError:  # TimeoutError is one
        log.warning("owner_tunnel.no_site", device=device.id)
        await ws.close()
        return
    started = time.monotonic()
    sent = [0, 0]
    tasks: set[asyncio.Future[None]] = set()
    try:
        await ws.accept()
        removed = asyncio.ensure_future(_until_removed(ws.app, repo, key, device.id))
        tasks = {
            removed,
            asyncio.ensure_future(_up(ws, writer, sent)),
            asyncio.ensure_future(_down(ws, reader, sent)),
        }
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        with contextlib.suppress(Exception):  # the phone may be gone already
            await ws.close(REFUSED if removed.done() else 1000)
    finally:
        for task in tasks:
            task.cancel()
        # Either end hanging up shows as an error in the pipe that was using it.
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.transport.abort()
        log.info(
            "owner_tunnel.closed",
            device=device.id,
            up=sent[0],
            down=sent[1],
            seconds=round(time.monotonic() - started, 1),
        )


class NonceOut(BaseModel):
    nonce: str


@router.get("/owner-tunnel/nonce")
async def nonce(request: Request, response: Response) -> NonceOut:
    if client_ip.ingress(request) != "public":
        raise HTTPException(status_code=403, detail="only from outside")
    response.headers["Cache-Control"] = "no-store"
    return NonceOut(nonce=enrollment.b64url(request.app.state.owner_tunnel_nonces.make()))


@router.websocket("/owner-tunnel")
async def owner_tunnel(ws: WebSocket) -> None:
    """Closing before the pipe is accepted answers the upgrade with a plain 403."""
    # The public site alone: at home the phone dials the owner site itself, and one of these
    # inside another would go round in circles.
    limiter = cast(TokenBucket, ws.app.state.owner_tunnel_rate_limiter)
    if client_ip.ingress(ws) != "public" or not limiter.allow(client_ip.client_ip(ws) or "unknown"):
        await ws.close()
        return
    met = await _met(ws)
    open_now = cast("dict[str, int]", ws.app.state.owner_tunnels_open)
    if met is None or open_now.get(met[1].id, 0) >= MAX_PER_DEVICE:
        await ws.close()
        return
    key, device = met
    open_now[device.id] = open_now.get(device.id, 0) + 1
    try:
        await _carry(ws, key, device)
    finally:
        open_now[device.id] -= 1
        if not open_now[device.id]:
            del open_now[device.id]
