"""The `jcontrol` sidecar: JBrain's agent on the owner's PCs, through JControl.

JControl (jeffmhopkins/JControl) lets an agent on another machine on the LAN use a PC's
MCP tools over the PC's own QUIC endpoint (its ADR-0024), with the agent's side published
as one headless binary, `jcontrol mcp --remote <pc>`. This sidecar keeps that binary
(release.py, the newest release, checksum checked), runs one such process per PC JBrain
pairs with (agents.py), and lets the api reach them over HTTP.

HOST NETWORK, like `cast`: the binary finds PCs by mDNS multicast, which never reaches a
bridge network. But this port is NOT for the LAN: it listens on the docker bridge
gateway alone, the address the api reaches as host.docker.internal (adguard's rule),
answers only peers on a docker bridge's subnet (Linux answers for a local address on any
interface, so a LAN host routing to it could otherwise connect), and checks a bearer,
`jcontrol.token`, from its own secrets volume before reading any body. That volume holds
that one token and nothing else (growbot's rule): this container runs a binary fetched
from GitHub, so it must not hold every other caller's token either.

    GET  /healthz
    GET  /state                   the binary's version (or why there is none) and each
                                  served PC: running, pairing, its recent log lines
    POST /discover                the PCs offering to pair now (`--list`)
    POST /pair    {"pc"}          serve that PC, asking it to pair (a fresh process)
    POST /forget  {"pc"}          stop serving it (JControl keeps its own record until
                                  the owner removes the agent there)
    POST /call    {"pc", "tool", "arguments"}
                                  one MCP tool call, from the allowed set only
    POST /update                  check for a newer release now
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
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import agents
import release

PORT = int(os.environ.get("JCONTROL_PORT", "19191"))
TOKEN_PATH = os.environ.get("JCONTROL_TOKEN_PATH", "/run/jbrain-jcontrol/jcontrol.token")
DATA = Path(os.environ.get("JCONTROL_DATA", "/data"))
MAX_BODY = 64 * 1024
# The owner's PCs update themselves; the box looks for a newer build this often.
RECHECK_S = 6 * 3600
SIOCGIFADDR = 0x8915
# Docker names its bridges `docker0` and `br-<12 hex>`; their routes are the only peers.
# Exact, so a host bridge like `br-lan` doesn't admit the LAN.
BRIDGE_NAME = re.compile(r"docker\d+|br-[0-9a-f]{12}")

Reply = tuple[int, bytes]


def read_token(path: str = TOKEN_PATH) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read().strip() or None
    except OSError:
        return None


def authorised(header: str, expected: bytes | None) -> bool:
    scheme, _, presented = header.partition(" ")
    if scheme.lower() != "bearer" or not expected:
        return False
    return hmac.compare_digest(presented.strip().encode("latin-1"), expected)


def bridge_address(ifname: str = "docker0") -> str | None:
    """The docker bridge gateway's IPv4 address, or None when there is no such bridge."""
    override = os.environ.get("JCONTROL_BIND", "").strip()
    if override:
        return override
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            raw = fcntl.ioctl(s.fileno(), SIOCGIFADDR, struct.pack("256s", ifname.encode()[:15]))
        except OSError:
            return None
    return socket.inet_ntoa(raw[20:24])


def bridge_networks(route_table: str = "/proc/net/route") -> list[ipaddress.IPv4Network]:
    """The subnets routed to docker bridges, from the host's own routing table.

    Listening on docker0's address is not enough: Linux answers for any local address on
    any interface, so a LAN host that routes 172.17.0.0/16 via the box could still connect.
    """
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
    # The box itself (the container's healthcheck shares the host's network) arrives from
    # the address it dialled; Linux drops a LAN packet claiming a local source as martian.
    if addr.is_loopback or (own is not None and host == own):
        return True
    return isinstance(addr, ipaddress.IPv4Address) and any(addr in n for n in networks())


def body_length(header: str | None) -> int | None:
    """Content-Length as a size to read, or None when it is not one (negative, junk)."""
    try:
        length = int(header or 0)
    except ValueError:
        return None
    return length if 0 <= length <= MAX_BODY else None


class Binary:
    """The installed headless build, kept current in the background."""

    def __init__(
        self,
        root: Path,
        install: Callable[[Path], release.Installed] = release.install,
        on_new: Callable[[], None] = lambda: None,
    ) -> None:
        self.root = root
        self._install = install
        self._on_new = on_new
        self.current = release.installed(root)
        self.error: str | None = None
        self.checked_at: float | None = None
        self._lock = threading.Lock()

    def path(self) -> Path | None:
        return self.current.path if self.current else None

    def refresh(self) -> None:
        with self._lock:
            try:
                got = self._install(self.root)
            except Exception as exc:  # noqa: BLE001 - one bad check must not end the checks

                self.error = str(exc)
                got = None
            self.checked_at = time.time()
            changed = got is not None and (
                self.current is None or got.version != self.current.version
            )
            if got is not None:
                self.current, self.error = got, None
        if changed:
            self._on_new()

    def state(self) -> dict[str, Any]:
        return {
            "version": self.current.version if self.current else None,
            "error": self.error,
            "checked_at": self.checked_at,
        }


def _json(code: int, body: Any) -> Reply:
    return code, json.dumps(body).encode()


def _pc_of(body: dict[str, Any]) -> str | None:
    return agents.valid_pc(body.get("pc"))


def route(
    method: str,
    path: str,
    auth_header: str,
    body: bytes,
    pool: agents.Agents,
    binary: Binary,
    token: Callable[[], bytes | None] = read_token,
    discover: Callable[[Path, Path], dict[str, Any]] = agents.discover,
) -> Reply:
    if method == "GET" and path == "/healthz":
        return _json(200, {"ok": True})
    if not authorised(auth_header, token()):
        return _json(401, {"error": "unauthorized"})
    if method == "GET" and path == "/state":
        return _json(200, {"binary": binary.state(), "pcs": pool.state()})
    if method != "POST":
        return _json(404, {"error": "no such route"})
    try:
        req = json.loads(body or b"{}")
    except ValueError:
        return _json(400, {"error": "body must be JSON"})
    if not isinstance(req, dict):
        return _json(400, {"error": "body must be a JSON object"})
    if path == "/update":
        binary.refresh()
        return _json(200, binary.state())
    exe = binary.path()
    if path == "/discover":
        if exe is None:
            return _json(503, {"error": binary.error or "JControl isn't installed yet"})
        try:
            return _json(200, discover(exe, pool.key_dir))
        except agents.AgentError as exc:
            return _json(503, {"error": str(exc)})
    if path not in ("/pair", "/forget", "/call"):
        return _json(404, {"error": "no such route"})
    pc = _pc_of(req)
    if pc is None:
        return _json(400, {"error": "pc must be a PC's name, 1 to 63 printable characters"})
    if path == "/forget":
        return _json(200, {"pc": pc, "forgot": pool.forget(pc)})
    if exe is None:
        return _json(503, {"error": binary.error or "JControl isn't installed yet"})
    try:
        if path == "/pair":
            return _json(200, pool.pair(pc))
        tool = req.get("tool")
        arguments = {} if req.get("arguments") is None else req.get("arguments")
        if not isinstance(tool, str) or not isinstance(arguments, dict):
            return _json(400, {"error": 'body must be {"pc", "tool", "arguments": {...}}'})
        if tool not in pool.allowed:
            return _json(403, {"error": f"{tool} isn't allowed from JBrain"})
        return _json(200, pool.call(pc, tool, arguments))
    except agents.AgentError as exc:
        return _json(409, {"error": str(exc)})


def gate(
    method: str,
    path: str,
    peer: str,
    peer_ok: bool,
    auth_header: str,
    token: Callable[[], bytes | None] = read_token,
) -> Reply | None:
    """The answer a request gets before its body is read, or None to go on to route().

    /healthz is answered ahead of the peer filter: Docker's probe on the box reached this
    port from a source the filter refused (a 403 in the health log while the api's calls
    from the bridge worked), and the answer is a fixed {"ok": true} that reads nothing,
    runs nothing and holds no secret. Everything else keeps the filter, then the token.
    """
    if method == "GET" and path == "/healthz":
        return _json(200, {"ok": True})
    if not peer_ok:
        # The refused address goes back to its own sender: it tells the health log (or
        # whoever hits this) which source the filter saw, and tells them nothing new.
        return _json(403, {"error": f"not from a docker bridge: {peer}"})
    if not authorised(auth_header, token()):
        # Before the body is read: an unauthenticated caller costs nothing.
        return _json(401, {"error": "unauthorized"})
    return None


def serve(
    pool: agents.Agents,
    binary: Binary,
    address: str,
    port: int = PORT,
    networks: Callable[[], list[ipaddress.IPv4Network]] = bridge_networks,
) -> None:
    class Handler(BaseHTTPRequestHandler):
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
                code, raw = route(method, self.path, auth, body, pool, binary)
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


def keep_current(binary: Binary, every: float = RECHECK_S) -> None:
    while True:
        try:
            binary.refresh()
        except Exception as exc:  # noqa: BLE001 - a failed restart must not end the checks
            print(f"[jcontrol] release check failed: {exc!r}", flush=True)
        time.sleep(every)


def resume(pool: agents.Agents) -> None:
    try:
        pool.resume()
    except Exception as exc:  # noqa: BLE001 - serve anyway, so /state and /update can say why
        print(f"[jcontrol] couldn't resume the saved PCs: {exc!r}", flush=True)


def main() -> int:
    address = bridge_address()
    if address is None:
        # Never fall back to 0.0.0.0: that would put the control port on the LAN.
        print("[jcontrol] no docker0 address to listen on", flush=True)
        return 1
    holder: list[agents.Agents] = []
    binary = Binary(DATA / "bin", on_new=lambda: holder[0].restart_all())
    pool = agents.Agents(DATA, binary.path)
    holder.append(pool)
    print(f"[jcontrol] starting; resuming {len(pool.targets())} paired PC(s)", flush=True)
    # In the background: each PC's handshake can take INIT_TIMEOUT_S, and /healthz (and the
    # api's /state) should answer from the first second, not after every PC has.
    threading.Thread(target=resume, args=(pool,), daemon=True).start()
    threading.Thread(target=keep_current, args=(binary,), daemon=True).start()
    # Said once, so an empty log is never the only thing the owner's Services page shows.
    print(f"[jcontrol] serving on {address}:{PORT}", flush=True)
    serve(pool, binary, address)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
