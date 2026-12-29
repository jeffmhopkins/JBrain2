"""The `lanwatch` sidecar: whether the devices the owner chose are on the home network.

HOST NETWORK, because a container on a docker bridge sees only its own bridge: the house's
LAN, and the kernel's table of who answers on it, exist only in the host's network
namespace. That makes this the one container whose job is to look at the LAN, so it is kept
small and alone: Python's standard library, our own code only, no capabilities at all (the
nudge is an ordinary UDP send and the table is read over netlink, neither of which needs
one), a read-only filesystem, and no data of its own (lan.py stores nothing).

Its port is NOT for the LAN (jcontrol's rule): it listens on the docker bridge gateway
alone, the address the api reaches as host.docker.internal, answers only peers on a docker
bridge's subnet, and checks a bearer, `lanwatch.token`, from its own secrets volume before
reading any body. That volume holds that one token: a container on the host network must
not hold every other caller's token.

    GET  /healthz
    POST /presence {"macs": [...], "hints": [...], "sweep": true, "settle": 10, "wait": true}
                   whether each MAC answers on the LAN now (lan.presence), with the
                   address it answered on. `hints` are the addresses the caller last
                   saw them on; `sweep: false` nudges only those (the 30 s check),
                   and a LAN too wide to sweep is nudged only at them. Takes `settle`
                   seconds (lan.SETTLE_S, 10 unless LANWATCH_SETTLE_S says otherwise; held
                   to 0.5-10). `wait: false` is the watch's fast look at offline devices:
                   it never queues, so it is a 429 at once while a check runs or one is
                   waiting its turn.
    POST /discover {}
                   every device answering on the LAN now (lan.discover): address, MAC,
                   a private-MAC flag and a hostname where a reverse lookup answers.
                   THE ONE ROUTE THAT NAMES OTHER DEVICES. It is acceptable because the
                   owner starts it by hand to pick a device to watch, sees it once, and
                   the box keeps no list of it (its reverse lookups go through the home
                   DNS and may show in its query log); it sits behind the same peer and
                   bearer gate as /presence. Both routes wait their turn for the one
                   check at a time (LOCK_WAIT_S) before a 429. Takes ~10 s plus at
                   most lan.NAME_BUDGET_S.
"""

from __future__ import annotations

import fcntl
import hmac
import ipaddress
import json
import os
import re
import socket
import struct
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import lan

PORT = int(os.environ.get("LANWATCH_PORT", "19192"))
TOKEN_PATH = os.environ.get("LANWATCH_TOKEN_PATH", "/run/jbrain-lanwatch/lanwatch.token")
MAX_BODY = 16 * 1024
# The owner watches a handful of devices; a cap keeps one request's reply small.
MAX_MACS = 64
SIOCGIFADDR = 0x8915
# Docker names its bridges `docker0` and `br-<12 hex>`; their routes are the only peers.
BRIDGE_NAME = re.compile(r"docker\d+|br-[0-9a-f]{12}")

Reply = tuple[int, bytes]
# One check at a time: two sweeps at once would only double the LAN traffic.
_checking = threading.Lock()
# A presence check meeting the owner's discover (or the other way round) waits its turn
# rather than failing: the watch would otherwise read a busy sidecar as "can't see the
# Wi-Fi", and the picker would refuse. Past this it is still a 429.
LOCK_WAIT_S = 25.0
# The fast look's shortest, and the longest a caller may ask for: the normal check's 10 s, or
# more where LANWATCH_SETTLE_S set the box's own wait longer.
MIN_SETTLE_S = 0.5
MAX_SETTLE_S = max(10.0, lan.SETTLE_S)
# How many requests are queued for the lock. A request that will not wait gives way to
# them, so the watch's fast look every 2 s can never keep its 30 s check or the owner's
# discover from their turn.
_waiting = 0
_waiting_lock = threading.Lock()


def read_token(path: str = TOKEN_PATH) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read().strip() or None
    except OSError:
        return None


def authorized(header: str, expected: bytes | None) -> bool:
    scheme, _, presented = header.partition(" ")
    if scheme.lower() != "bearer" or not expected:
        return False
    return hmac.compare_digest(presented.strip().encode("latin-1"), expected)


def bridge_address(ifname: str = "docker0") -> str | None:
    """The docker bridge gateway's IPv4 address, or None when there is no such bridge."""
    override = os.environ.get("LANWATCH_BIND", "").strip()
    if override:
        return override
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            raw = fcntl.ioctl(s.fileno(), SIOCGIFADDR, struct.pack("256s", ifname.encode()[:15]))
        except OSError:
            return None
    return socket.inet_ntoa(raw[20:24])


def bridge_networks(route_table: str = "/proc/net/route") -> list[ipaddress.IPv4Network]:
    """The subnets routed to docker bridges. Listening on docker0's address is not enough:
    Linux answers for any local address on any interface, so a LAN host routing to it could
    still connect."""
    found = []
    try:
        with open(route_table) as f:
            rows = f.read().splitlines()[1:]
    except OSError:
        return []
    for row in rows:
        cols = row.split()
        if len(cols) < 8 or not BRIDGE_NAME.fullmatch(cols[0]):
            continue
        try:
            dest = socket.inet_ntoa(struct.pack("<I", int(cols[1], 16)))
            mask = socket.inet_ntoa(struct.pack("<I", int(cols[7], 16)))
            found.append(ipaddress.IPv4Network(f"{dest}/{mask}", strict=False))
        except (ValueError, struct.error):
            continue
    return found


def peer_allowed(
    host: str, networks: Callable[[], list[ipaddress.IPv4Network]], own: str | None = None
) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.is_loopback or (own is not None and host == own):
        return True
    return isinstance(addr, ipaddress.IPv4Address) and any(addr in n for n in networks())


def body_length(header: str | None) -> int | None:
    try:
        length = int(header or 0)
    except ValueError:
        return None
    return length if 0 <= length <= MAX_BODY else None


def _json(code: int, body: Any) -> Reply:
    return code, json.dumps(body).encode()


def gate(
    method: str,
    path: str,
    peer: str,
    peer_ok: bool,
    auth_header: str,
    token: Callable[[], bytes | None] = read_token,
) -> Reply | None:
    """The answer a request gets before its body is read, or None to go on to route().
    /healthz is a fixed answer that reads nothing, so Docker's probe needs no token."""
    if method == "GET" and path == "/healthz":
        return _json(200, {"ok": True})
    if not peer_ok:
        return _json(403, {"error": f"not from a docker bridge: {peer}"})
    if not authorized(auth_header, token()):
        return _json(401, {"error": "unauthorized"})
    return None


def _hints(value: object) -> list[str] | None:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_MACS:
        return None
    out: list[str] = []
    for h in value:
        if not isinstance(h, str):
            return None
        try:
            out.append(str(ipaddress.IPv4Address(h)))
        except ValueError:
            return None
    return out


def _take(wait: bool) -> bool:
    global _waiting
    if not wait:
        with _waiting_lock:
            return _waiting == 0 and _checking.acquire(blocking=False)
    with _waiting_lock:
        _waiting += 1
    try:
        return _checking.acquire(timeout=LOCK_WAIT_S)
    finally:
        with _waiting_lock:
            _waiting -= 1


def _one_at_a_time(run: Callable[[], dict[str, Any]], *, wait: bool = True) -> Reply:
    if not _take(wait):
        return _json(429, {"error": "a check is already running"})
    try:
        result = run()
    except OSError as exc:
        return _json(503, {"error": f"couldn't read the network: {exc}"})
    except RuntimeError as exc:
        # The name lookups' pool refusing work (the interpreter shutting down).
        return _json(503, {"error": f"couldn't look the network up: {exc}"})
    finally:
        _checking.release()
    return _json(200 if result.get("ok") else 503, result)


def route(
    method: str,
    path: str,
    body: bytes,
    check: Callable[..., dict[str, Any]] = lan.presence,
    look: Callable[[], dict[str, Any]] = lan.discover,
) -> Reply:
    if method != "POST" or path not in ("/presence", "/discover"):
        return _json(404, {"error": "no such route"})
    try:
        req = json.loads(body or b"{}")
    except ValueError:
        return _json(400, {"error": "body must be JSON"})
    if not isinstance(req, dict):
        return _json(400, {"error": "body must be a JSON object"})
    if path == "/discover":
        return _one_at_a_time(look)
    raw = req.get("macs")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_MACS:
        return _json(400, {"error": f"macs must be a list of 1 to {MAX_MACS} addresses"})
    macs: list[str] = []
    for m in raw:
        mac = lan.normal_mac(m)
        if mac is None:
            return _json(400, {"error": "each mac must be a hardware address like aa:bb:cc:dd:ee:ff"})
        if mac not in macs:
            macs.append(mac)
    hints = _hints(req.get("hints"))
    if hints is None:
        return _json(400, {"error": "hints must be a list of IPv4 addresses"})
    sweep = req.get("sweep", True)
    if not isinstance(sweep, bool):
        return _json(400, {"error": "sweep must be true or false"})
    raw_settle = req.get("settle", lan.SETTLE_S)
    try:
        if isinstance(raw_settle, bool) or not isinstance(raw_settle, int | float):
            raise ValueError
        settle = float(raw_settle)
        if settle != settle:
            raise ValueError
    except (ValueError, OverflowError):
        return _json(400, {"error": "settle must be a number of seconds"})
    settle = min(MAX_SETTLE_S, max(MIN_SETTLE_S, settle))
    wait = req.get("wait", True)
    if not isinstance(wait, bool):
        return _json(400, {"error": "wait must be true or false"})
    return _one_at_a_time(lambda: check(macs, hints, sweep=sweep, settle=settle), wait=wait)


def serve(
    address: str,
    port: int = PORT,
    networks: Callable[[], list[ipaddress.IPv4Network]] = bridge_networks,
) -> None:
    class Handler(BaseHTTPRequestHandler):
        # A client that opens a connection and never finishes must not hold its thread for
        # good: any container on a docker bridge can reach this port before the gate runs.
        timeout = 15

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

        def _reply(self, method: str) -> None:
            auth = self.headers.get("Authorization", "")
            length = body_length(self.headers.get("Content-Length"))
            peer = self.client_address[0]
            early = gate(method, self.path, peer, peer_allowed(peer, networks, address), auth)
            if early is not None:
                code, raw = early
            elif length is None:
                code, raw = _json(413, {"error": "body too large or no valid length"})
            else:
                body = self.rfile.read(length) if length else b""
                code, raw = route(method, self.path, body)
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's interface
            self._reply("GET")

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's interface
            self._reply("POST")

    ThreadingHTTPServer((address, port), Handler).serve_forever()


def main() -> None:
    address = bridge_address()
    if address is None:
        raise SystemExit("[lanwatch] no docker0 address: nowhere to listen")
    print(f"[lanwatch] listening on {address}:{PORT}", flush=True)
    serve(address)


if __name__ == "__main__":
    main()
