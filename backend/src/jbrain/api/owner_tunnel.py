"""The owner app's way to the box from outside the home (docs/plans/OWNER_TUNNEL_PLAN.md §3.3).

A paired phone opens this WebSocket on the public site, through Cloudflare, and gets a pipe to
Caddy's owner site. The phone's TLS starts and ends inside that pipe, with the box's own CA on
one end and the phone's certificate on the other, so everything carried here is ciphertext to
Cloudflare and to this module.

The handshake below only keeps strangers from using the box as a relay. It protects nothing
carried: whoever sits in the middle can write into the pipe once a real phone has opened it, and
reaches only what anything on the home network can, a TLS port that demands a phone's
certificate. Caddy sees the api's own address on these connections, which is on a container
network, so nothing that comes this way passes for home (`client_ip.from_home`).
"""

import asyncio
import contextlib
import json
import secrets
import time
from typing import Any, cast

import structlog
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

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
HELLO_TIMEOUT_S = 10.0
DIAL_TIMEOUT_S = 5.0
MAX_HELLO = 2048
CHUNK = 64 * 1024
#: Open pipes one phone may hold: its proxy allows the page 64, and its services a few more.
MAX_PER_DEVICE = 96

REFUSED = 4403
TOO_MANY = 4429
NO_SITE = 1011


def _signer(hello: str, nonce: bytes) -> str | None:
    """The key hash of the phone that signed `nonce`, or None for anything malformed."""
    if len(hello) > MAX_HELLO:
        return None
    try:
        said = json.loads(hello)
        key = serialization.load_der_public_key(enrollment.b64url_decode(said["key"]))
        if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp384r1":
            return None
        key.verify(
            enrollment.b64url_decode(said["sig"]), HELLO_LABEL + nonce, ec.ECDSA(hashes.SHA384())
        )
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        InvalidSignature,
        UnsupportedAlgorithm,
    ):
        return None
    return keys.public_key_sha256(key)


async def _greet(ws: WebSocket, repo: OwnerDeviceRepo) -> tuple[str, OwnerDeviceInfo] | None:
    nonce = secrets.token_bytes(32)
    await ws.send_text(json.dumps({"nonce": enrollment.b64url(nonce)}))
    try:
        message = await asyncio.wait_for(ws.receive(), HELLO_TIMEOUT_S)
    except TimeoutError:
        return None
    key = _signer(message.get("text") or "", nonce)
    device = await repo.touch_active(key, OWNER_INGRESS) if key else None
    return (key, device) if key and device is not None and device.confirmed else None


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


async def _carry(
    ws: WebSocket, repo: OwnerDeviceRepo, key: str, device: OwnerDeviceInfo, settings: Settings
) -> None:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(settings.owner_site_host, settings.owner_site_port),
            DIAL_TIMEOUT_S,
        )
    except OSError:  # TimeoutError is one
        log.warning("owner_tunnel.no_site", device=device.id)
        await ws.close(NO_SITE)
        return
    started = time.monotonic()
    sent = [0, 0]
    removed = asyncio.ensure_future(_until_removed(ws.app, repo, key, device.id))
    tasks = {
        removed,
        asyncio.ensure_future(_up(ws, writer, sent)),
        asyncio.ensure_future(_down(ws, reader, sent)),
    }
    try:
        await ws.send_text(json.dumps({"ok": True}))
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


@router.websocket("/owner-tunnel")
async def owner_tunnel(ws: WebSocket) -> None:
    # The public site alone: at home the phone dials the owner site itself, and one of these
    # inside another would go round in circles.
    limiter = cast(TokenBucket, ws.app.state.owner_tunnel_rate_limiter)
    if client_ip.ingress(ws) != "public" or not limiter.allow(client_ip.client_ip(ws) or "unknown"):
        await ws.close(REFUSED)
        return
    await ws.accept()
    repo = cast(OwnerDeviceRepo, ws.app.state.owner_device_repo)
    open_now = cast("dict[str, int]", ws.app.state.owner_tunnels_open)
    try:
        met = await _greet(ws, repo)
        if met is None:
            await ws.close(REFUSED)
            return
        key, device = met
        if open_now.get(device.id, 0) >= MAX_PER_DEVICE:
            await ws.close(TOO_MANY)
            return
        open_now[device.id] = open_now.get(device.id, 0) + 1
        try:
            await _carry(ws, repo, key, device, cast(Settings, ws.app.state.settings))
        finally:
            open_now[device.id] -= 1
            if not open_now[device.id]:
                del open_now[device.id]
    except (WebSocketDisconnect, RuntimeError):
        # It hung up mid-greeting; Starlette raises RuntimeError for a send after that.
        return
