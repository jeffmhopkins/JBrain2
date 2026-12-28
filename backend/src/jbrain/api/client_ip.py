"""Who is actually on the other end of a request — through Caddy, and through the tunnel.

Every request a browser or a panel makes arrives from Caddy, so `request.client.host` is the
proxy container's address for all of them: every rate limiter keyed on it was one global
bucket, and `nudge` read the first `X-Forwarded-For` hop, which a client can write itself.

What can be trusted, and why:

- **`X-Real-IP`, only when the TCP peer is the proxy.** Caddy sets it from its own peer
  (`header_up X-Real-IP {remote_host}` in `deploy/Caddyfile`), overwriting whatever the client
  sent. Anything else that reaches the api directly — a pysandbox container on its
  own network — can forge the header, so for any other peer the socket address is the answer.
- **`Cf-Connecting-IP`, only when `X-Real-IP` is the `cloudflared` container.** In tunnel mode
  Caddy's peer is the connector, and Cloudflare's edge sets the header. In direct mode a LAN
  client reaching Caddy's published port can send the same header, so it is read only when the
  hop before Caddy is provably the connector — by its resolved address, not by "a private
  address" or the bridge range, which the docker gateway that published-port and hairpin
  connections arrive from also matches.

The two service names are resolved off the request path (`refresh`, from a lifespan task) and
read from a cache here, so no request ever waits on DNS. A name that does not resolve — the
`cloudflared` service off its profile, or no compose network at all in a test — trusts nothing,
which degrades to the socket address: the old single bucket, never a spoofable one.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import re
import socket
from collections.abc import Iterator

import structlog
from starlette.requests import HTTPConnection

log = structlog.get_logger(__name__)

PROXY_SERVICE = "proxy"
TUNNEL_SERVICE = "cloudflared"

#: How often the addresses are re-resolved. A recreated container can come back on a new
#: address; until the next refresh its traffic keys on the socket address, which is safe.
REFRESH_S = 60.0

_resolved: dict[str, frozenset[str]] = {}
_pinned: dict[str, frozenset[str]] | None = None


def _norm(value: str) -> str | None:
    """A canonical address string, or None for anything that is not an IP address.

    IPv4-mapped IPv6 (`::ffff:a.b.c.d`) folds to the IPv4 form so a dual-stack socket and the
    resolver agree."""
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip)


def _addrs(name: str) -> frozenset[str]:
    if _pinned is not None:
        return _pinned.get(name, frozenset())
    return _resolved.get(name, frozenset())


async def _resolve(name: str) -> frozenset[str]:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(name, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return frozenset()
    found = {_norm(str(info[4][0])) for info in infos}
    return frozenset(a for a in found if a)


async def refresh() -> None:
    """Re-resolve the proxy and tunnel services. Never raises: a failure trusts nothing."""
    for name in (PROXY_SERVICE, TUNNEL_SERVICE):
        addrs = await _resolve(name)
        if addrs != _resolved.get(name):
            log.info("client_ip.resolved", service=name, addrs=sorted(addrs))
        _resolved[name] = addrs


async def refresh_forever() -> None:
    """The lifespan task: resolve now, then keep the cache current."""
    while True:
        await refresh()
        await asyncio.sleep(REFRESH_S)


@contextlib.contextmanager
def pinned(
    *,
    proxy: tuple[str, ...] = (),
    tunnel: tuple[str, ...] = (),
    networks: tuple[str, ...] = ("172.18.0.0/16",),
) -> Iterator[None]:
    """Fix the service addresses for a test, ignoring whatever the lifespan resolves."""
    global _pinned
    prev = _pinned
    _pinned = {
        PROXY_SERVICE: frozenset(proxy),
        TUNNEL_SERVICE: frozenset(tunnel),
        "networks": frozenset(networks),
    }
    try:
        yield
    finally:
        _pinned = prev


def client_ip(conn: HTTPConnection) -> str | None:
    """The originating client's address for a request or a WebSocket (see the module doc)."""
    if conn.client is None:
        return None
    peer = conn.client.host
    if _norm(peer) not in _addrs(PROXY_SERVICE):
        return peer
    real = _norm(conn.headers.get("x-real-ip", ""))
    if real is None:
        return peer
    if real in _addrs(TUNNEL_SERVICE):
        return _norm(conn.headers.get("cf-connecting-ip", "")) or real
    return real


def via_tunnel(conn: HTTPConnection) -> bool:
    """Whether the request reached Caddy from cloudflared, whatever site it named. The
    enrollment route refuses those: a stolen tunnel token could point the tunnel at the LAN
    site, and `client_ip` would then report the address Cloudflare claims."""
    if conn.client is None or _norm(conn.client.host) not in _addrs(PROXY_SERVICE):
        return False
    return _norm(conn.headers.get("x-real-ip", "")) in _addrs(TUNNEL_SERVICE)


#: The ingress names Caddy stamps on every request it forwards (`X-JBrain-Ingress`,
#: docs/plans/OWNER_TUNNEL_PLAN.md §3.2). Each site sets its own, overwriting the client's.
INGRESSES = frozenset({"public", "lan", "owner-tunnel"})
_DEVICE_RE = re.compile(r"^[0-9a-f]{64}$")


def ingress(conn: HTTPConnection) -> str | None:
    """Which Caddy site a request came in on, or None when it did not come through Caddy
    (a container on the api's own networks) or names no known site. None grants nothing."""
    if conn.client is None or _norm(conn.client.host) not in _addrs(PROXY_SERVICE):
        return None
    value = conn.headers.get("x-jbrain-ingress", "")
    return value if value in INGRESSES else None


def through_caddy(conn: HTTPConnection) -> bool:
    """Whether the TCP peer is the proxy. Anything else reached the api on the box's own
    container networks: the api publishes no port."""
    return conn.client is not None and _norm(conn.client.host) in _addrs(PROXY_SERVICE)


def from_internet(conn: HTTPConnection) -> bool:
    """Whether a request may have crossed Cloudflare: the public site, any site the tunnel
    reached, the connector itself aimed straight at the api (a stolen tunnel token can point it
    anywhere), or anything carrying Cloudflare's client header. A browser's owner session is
    refused on all of them (OWNER_TUNNEL_PLAN.md wave F), because the edge sees its cookie and
    serves its page."""
    if "cf-connecting-ip" in conn.headers or via_tunnel(conn):
        return True
    if conn.client is not None and _norm(conn.client.host) in _addrs(TUNNEL_SERVICE):
        return True
    return ingress(conn) == "public"


def _own_networks(path: str = "/proc/net/route") -> list[ipaddress.IPv4Network]:
    """The container networks the api is on, from the kernel's routes. They include `edge`, the
    only one the proxy and cloudflared are on, so its gateway and every container are in them."""
    if _pinned is not None:
        return [ipaddress.IPv4Network(n) for n in _pinned.get("networks", ())]
    found = []
    try:
        with open(path) as routes:
            for line in routes.readlines()[1:]:
                fields = line.split()
                net, mask = (bytes.fromhex(fields[i])[::-1] for i in (1, 7))
                if any(mask):
                    found.append(ipaddress.IPv4Network((net, str(ipaddress.IPv4Address(mask)))))
    except (OSError, ValueError, IndexError):
        return []
    return found


def from_home(conn: HTTPConnection, subnet: str = "") -> bool:
    """Whether a request came over the home network, as far as the box can tell, for what must
    never be done from the internet even with the owner's session. Every doubt is a no.

    The LAN and owner sites only: the public one is Cloudflare's. Then the address Caddy saw has
    to be private and on none of the box's container networks. That rules out cloudflared
    whatever its address, a sandbox, and docker's gateway, which is what Caddy sees when docker
    relayed the connection (over IPv6, or from a tunnel aimed at the box's own port) and says
    nothing of where it began. Two things still look like home: a router that forwards the port
    and puts its own address on what it forwards, and a host-network container. `subnet`, the
    owner's home subnet setting, narrows it further."""
    if ingress(conn) not in ("lan", "owner-tunnel") or "cf-connecting-ip" in conn.headers:
        return False
    ours = _own_networks()
    try:
        address = ipaddress.ip_address(_norm(conn.headers.get("x-real-ip", "")) or "")
        home = address.is_private and (not subnet or address in ipaddress.ip_network(subnet))
    except ValueError:
        return False
    return bool(ours) and home and not any(address in network for network in ours)


def device_key(conn: HTTPConnection) -> str | None:
    """The enrolled phone a request came from: the hash of the client key Caddy verified on
    the owner site (`keys.public_key_sha256`). On any other site there is no such key, and
    whatever the header says is not believed."""
    if ingress(conn) != "owner-tunnel":
        return None
    value = conn.headers.get("x-jbrain-device", "")
    return value if _DEVICE_RE.fullmatch(value) else None
