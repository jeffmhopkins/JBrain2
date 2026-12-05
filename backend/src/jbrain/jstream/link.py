"""JBrain's pairing with the owner's JStream: find it, ask it, pin it, reach its MCP server.

The owner's rule (2026-12-05): no settings in JBrain. JBrain finds JStream by its DNS-SD
announcement (the host-networked `cast` sidecar asks, `deploy/cast/mdns.py`), asks to pair
with `POST /api/v1/pair/ask`, and JStream shows "JBrain wants to connect" with Allow and
Deny. Allow answers the held request with a device token. That is the same flow JStream's
own Stream Deck plugin uses, and it carries the trade JStream documents for it: the
certificate JBrain pins is the one it saw when it asked (trust on first use), so a machine
pretending to be JStream at that moment would be paired instead. The owner sees JBrain's
address in the prompt, and every later connection is held to that one certificate.

Only JStream's network listener admits a device token (TLS only, port 4456 by default),
so the owner turns on Settings › Devices › "Allow devices on my network" once in JStream.
A device token is never held by JStream's agent-approval prompt, so after Allow nothing
else asks.

The pairing is one `app.settings` row (`JSTREAM_PAIRING_KEY`), a credential the debug
console cannot read. A 401 from JStream (revoked, or unused for 30 days) drops it, and the
next ask pairs again.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import ssl
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Any

import httpx
import structlog
from fastapi import HTTPException

from jbrain.db.session import SessionContext
from jbrain.settings_store import JSTREAM_PAIRING_KEY, SqlSettingsStore
from jbrain.web.mcp_client import McpHttpClient

log = structlog.get_logger()

# The name JStream shows in its prompt and lists under Paired devices.
DEVICE_NAME = "JBrain"
PAIR_ASK_PATH = "/api/v1/pair/ask"
MCP_PATH = "/mcp"
# JStream holds an ask for 120 s; a little longer so its own answer, not ours, ends it.
ASK_WAIT_S = 130.0
CERT_READ_TIMEOUT_S = 5.0
# An outcome is kept this long, so the next tool call can say "denied" or "nobody answered".
OUTCOME_TTL_S = 15 * 60
# JStream's whole `tools/list` is well under 1 MB and its frames under 8 MB; anything past
# this is not JStream.
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
# An instance name is shown to the model and the owner: one DNS label at most, printable.
MAX_NAME_CHARS = 63


@dataclass(frozen=True)
class Found:
    """One JStream announcing itself: its computer's name and where its listener is."""

    name: str
    host: str
    port: int
    hostname: str = ""


@dataclass(frozen=True)
class Pairing:
    name: str
    host: str
    port: int
    hostname: str
    cert_pem: str
    fingerprint: str
    device_id: str
    token: str

    @property
    def base_url(self) -> str:
        return f"https://{_host_for_url(self.host)}:{self.port}"


@dataclass(frozen=True)
class AskState:
    """The latest ask: `pending` while JStream shows its prompt, then `paired`, `denied`,
    `timeout`, `busy` (JStream already has an ask open) or `failed` with `detail`."""

    target: Found
    status: str
    detail: str = ""
    at: float = 0.0


class JStreamError(RuntimeError):
    """JStream could not be reached, or refused in a way the owner has to act on."""


def _host_for_url(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def fingerprint(der: bytes) -> str:
    """SHA-256 as JStream shows it: 32 upper-case hex pairs joined by colons."""
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def pinned_context(cert_pem: str) -> ssl.SSLContext:
    """A client context that trusts exactly the pinned certificate. Host names are not
    checked: JStream's certificate names the machine as it named itself, and the pin, not
    a name, is the trust. X.509 strict mode is off because a self-signed leaf used as its
    own trust anchor is exactly what is being pinned."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cadata=cert_pem)
    return ctx


async def peer_certificate(host: str, port: int) -> bytes:
    """The DER certificate a TLS listener presents, read with verification off: the
    first-use half of trust on first use. Nothing is sent over this connection."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ctx), CERT_READ_TIMEOUT_S
        )
    except (OSError, TimeoutError, ssl.SSLError) as exc:
        raise JStreamError(f"couldn't open a TLS connection to {host}:{port} ({exc!r})") from exc
    try:
        sslobj = writer.get_extra_info("ssl_object")
        der = sslobj.getpeercert(binary_form=True) if sslobj is not None else None
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
    if not der:
        raise JStreamError(f"{host}:{port} presented no certificate")
    return der


class JStreamLink:
    """The one pairing, its ask in flight, and an MCP client for it.

    `discover` asks the LAN (the cast sidecar). `cert_reader` and `transport` are seams for
    tests; the real ones open sockets."""

    def __init__(
        self,
        store: SqlSettingsStore,
        discover: Callable[[], Awaitable[list[Found]]],
        *,
        cert_reader: Callable[[str, int], Awaitable[bytes]] = peer_certificate,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._discover = discover
        self._cert_reader = cert_reader
        self._transport = transport
        self._clock = clock
        self._ask: AskState | None = None
        self._task: asyncio.Task[None] | None = None
        # Bumped by `forget`, so an ask in flight then can never save what it brings back.
        self._generation = 0
        self._held = False

    async def discover(self) -> list[Found]:
        return await self._discover()

    async def pairing(self, ctx: SessionContext) -> Pairing | None:
        raw = await self._store.get(ctx, JSTREAM_PAIRING_KEY, None)
        if not isinstance(raw, dict):
            return None
        try:
            return Pairing(
                name=str(raw["name"]),
                host=str(raw["host"]),
                port=int(raw["port"]),
                hostname=str(raw.get("hostname") or ""),
                cert_pem=str(raw["cert_pem"]),
                fingerprint=str(raw["fingerprint"]),
                device_id=str(raw["device_id"]),
                token=str(raw["token"]),
            )
        except (KeyError, TypeError, ValueError):
            return None

    async def save(self, ctx: SessionContext, pairing: Pairing) -> None:
        await self._store.upsert(ctx, JSTREAM_PAIRING_KEY, asdict(pairing))

    async def forget(self, ctx: SessionContext) -> None:
        self._generation += 1
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._ask = None
        await self._store.upsert(ctx, JSTREAM_PAIRING_KEY, None)

    def held(self) -> bool:
        """Whether the last ask ended without a pairing (denied, timed out, busy, failed) or
        JStream revoked the pairing: then only the owner's say-so asks again, however long
        ago that was. The outcome's words go stale; this doesn't."""
        return self._held

    def hold(self) -> None:
        self._held = True

    def ask_state(self) -> AskState | None:
        """The latest ask, or None when there is none or its outcome has gone stale."""
        state = self._ask
        if state is None:
            return None
        if state.status != "pending" and self._clock() - state.at > OUTCOME_TTL_S:
            return None
        return state

    def asking(self) -> bool:
        return self._task is not None and not self._task.done()

    def start_ask(self, ctx: SessionContext, target: Found) -> AskState:
        """Ask `target` to pair, in the background: JStream holds the request until the
        owner answers (up to two minutes), far longer than a tool call should block."""
        if self.asking() and self._ask is not None:
            return self._ask
        self._ask = AskState(target, "pending", at=self._clock())
        self._held = False
        self._task = asyncio.create_task(self._run_ask(ctx, target))
        return self._ask

    async def _run_ask(self, ctx: SessionContext, target: Found) -> None:
        generation = self._generation
        try:
            status, detail = await self._ask_once(ctx, target, generation)
        except Exception as exc:  # noqa: BLE001 - the outcome is reported on the next call
            # The type only: a driver's message can quote a bound value, and the value being
            # saved here is the pairing, token included.
            log.warning("jstream.ask_failed", host=target.host, error=type(exc).__name__)
            status, detail = "failed", type(exc).__name__
        if generation != self._generation:
            return
        self._ask = AskState(target, status, detail, at=self._clock())
        self._held = status != "paired"
        log.info("jstream.ask_ended", host=target.host, status=status)

    async def _ask_once(
        self, ctx: SessionContext, target: Found, generation: int
    ) -> tuple[str, str]:
        der = await self._cert_reader(target.host, target.port)
        pem = ssl.DER_cert_to_PEM_cert(der)
        url = f"https://{_host_for_url(target.host)}:{target.port}{PAIR_ASK_PATH}"
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(10.0, read=ASK_WAIT_S),
                transport=self._transport,
                verify=pinned_context(pem),
                trust_env=False,
            ) as http:
                resp = await http.post(url, json={"name": DEVICE_NAME})
        except httpx.HTTPError as exc:
            return "failed", f"couldn't reach JStream at {target.host}:{target.port} ({exc!r})"
        if resp.status_code == 403:
            return "denied", ""
        if resp.status_code == 408:
            return "timeout", ""
        if resp.status_code == 429:
            return "busy", ""
        if resp.status_code == 404:
            return "failed", "this JStream pairs no devices (network access is off)"
        if resp.status_code != 200:
            return "failed", f"JStream answered HTTP {resp.status_code}"
        try:
            body: Any = resp.json()
            device_id, token = str(body["device_id"]), str(body["token"])
        except (ValueError, KeyError, TypeError):
            return "failed", "JStream's answer had no device token"
        if not token:
            return "failed", "JStream's answer had no device token"
        if generation != self._generation:
            # Forgotten while JStream waited for the owner: an Allow after that pairs nothing.
            return "failed", "forgotten before JStream answered"
        await self.save(
            ctx,
            Pairing(
                name=target.name,
                host=target.host,
                port=target.port,
                hostname=target.hostname,
                cert_pem=pem,
                fingerprint=fingerprint(der),
                device_id=device_id,
                token=token,
            ),
        )
        return "paired", ""

    def client(self, pairing: Pairing) -> McpHttpClient:
        """An MCP client for the pairing: its token as the bearer, its certificate pinned."""
        return McpHttpClient(
            pairing.base_url + MCP_PATH,
            timeout=60.0,
            transport=self._transport,
            headers={"Authorization": f"Bearer {pairing.token}"},
            verify=pinned_context(pairing.cert_pem),
            label="JStream",
            client_name=DEVICE_NAME,
            max_response_bytes=MAX_RESPONSE_BYTES,
        )

    async def relocate(self, ctx: SessionContext, pairing: Pairing) -> Pairing | None:
        """Find the paired JStream again after its address changed (DHCP, a new Wi-Fi):
        the instance that presents the PINNED certificate is it, whatever it is called
        now. Saves and returns the moved pairing, or None when none matches."""
        for found in await self._discover():
            if (found.host, found.port) == (pairing.host, pairing.port):
                continue
            try:
                der = await self._cert_reader(found.host, found.port)
            except JStreamError:
                continue
            if fingerprint(der) != pairing.fingerprint:
                continue
            moved = Pairing(
                **{
                    **asdict(pairing),
                    "host": found.host,
                    "port": found.port,
                    "hostname": found.hostname,
                    "name": found.name,
                }
            )
            await self.save(ctx, moved)
            return moved
        return None


def sidecar_discover(
    call: Callable[[], Awaitable[dict[str, Any]]],
) -> Callable[[], Awaitable[list[Found]]]:
    """Adapt the cast sidecar's `GET /mdns/jstream` to `JStreamLink`'s `discover`. The
    sidecar raises `HTTPException` (it serves the api's routes too); here that is a
    `JStreamError`, so the tool can say the helper, not JStream, is what failed."""

    async def discover() -> list[Found]:
        try:
            body = await call()
        except HTTPException as exc:
            raise JStreamError(
                f"the box's network-discovery helper (the cast sidecar) failed: {exc.detail}"
            ) from exc
        found: list[Found] = []
        for entry in body.get("found") or []:
            if not isinstance(entry, dict):
                continue
            try:
                host = str(entry["host"])
                port = int(entry["port"])
                name = clean_name(str(entry["name"]))
            except (KeyError, TypeError, ValueError):
                continue
            if not lan_address(host) or not 0 < port < 65536 or not name:
                continue
            found.append(Found(name, host, port, clean_name(str(entry.get("hostname") or ""))))
        return found

    return discover


def clean_name(raw: str) -> str:
    """An announced name as it may be shown: printable, one label's length. It came off the
    network, so whoever answered the query chose it."""
    printable = "".join(c for c in raw if c.isprintable())
    return " ".join(printable.split())[:MAX_NAME_CHARS]


def lan_address(host: str) -> bool:
    """Whether `host` is an address a JStream on the house network could have: a private
    or link-local IP literal, never loopback or unspecified. A forged answer could
    otherwise point the api's TLS connection at a service inside the box."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        # `::ffff:172.18.0.2` reaches what `172.18.0.2` does, so it is judged as that.
        address = address.ipv4_mapped
    if address in _THIS_NETWORK:
        return False
    if address.is_loopback or address.is_unspecified or address.is_multicast:
        return False
    if any(address in net for net in _DOCKER_POOLS):
        return False
    return address.is_private or address.is_link_local


_THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")
# Docker's default bridge pools on the box (172.17-31.x.x): the api's own neighbours (db,
# the model servers) live there, and a house network almost never does.
_DOCKER_POOLS = tuple(ipaddress.ip_network(f"172.{second}.0.0/16") for second in range(17, 32))
