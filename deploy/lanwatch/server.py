"""The `lanwatch` sidecar: whether the devices the owner chose are on the home network.

HOST NETWORK, because a container on a docker bridge sees only its own bridge: the house's
LAN, and the kernel's table of who answers on it, exist only in the host's network
namespace. That makes this the one container whose job is to look at the LAN, so it is kept
small and alone: Python's standard library, our own code only, a read-only filesystem, and no
data of its own (lan.py stores nothing, hear.py keeps a watched MAC's latest sighting in
memory). The nudge is an ordinary UDP send and the table is read over netlink, neither of
which needs a capability.

CAP_NET_RAW, for hear.py's listener alone (L5). Docker can't hand a capability to a non-root
user (it sets no ambient capabilities, and no-new-privileges makes the kernel ignore a file
capability), so the process starts as root holding exactly NET_RAW, SETUID and SETGID and
opens the one packet socket, its filter attached and locked. It then forks: the child keeps
that socket and becomes LISTEN_AS_UID, the parent closes it and becomes RUN_AS_UID (the
api's uid, for lanwatch.token). A full change of uid from root clears every capability,
and `drop_privileges` checks that it did (no permitted, effective or ambient capability
left, no id of 0, every real, effective and saved id the new one, the child's not the
server's) or refuses to go on. So the server answering requests holds no raw socket, and
the child holding one can't read the token, signal or trace the server (another uid), open
a raw socket, or change its filter. It can still open ordinary sockets, set unprivileged
options on its packet socket, and send a frame on the LAN with it; it takes no input but
the frames the filter passes. The two talk over a socketpair, the child sending sightings
one way (hear.listen and hear.receive). A listener that stopped can't be started again in
place (opening its socket needs the root the process gave up): /healthz says `deaf`, and
restarting the container (Ops → Services → lanwatch) brings it back.

Its port is NOT for the LAN (jcontrol's rule): it listens on the docker bridge gateway
alone, the address the api reaches as host.docker.internal, answers only peers on a docker
bridge's subnet, and checks a bearer, `lanwatch.token`, from its own secrets volume before
reading any body. That volume holds that one token: a container on the host network must
not hold every other caller's token.

    GET  /healthz  {"ok": true, "listener": "hearing" | "deaf"}, always 200
    POST /presence {"macs": [...], "hints": [...], "sweep": true, "settle": 10, "wait": true}
                   whether each MAC answers on the LAN now (lan.presence), with the
                   address it answered on. `hints` are the addresses the caller last
                   saw them on; `sweep: false` nudges only those (the 30 s check),
                   and a LAN too wide to sweep is nudged only at them. Takes `settle`
                   seconds (lan.SETTLE_S, 10 unless LANWATCH_SETTLE_S says otherwise; held
                   to 0.5-10). `wait: false` is the watch's fast look at offline devices:
                   it never queues, so it is a 429 at once while a check runs or one is
                   waiting its turn.
    POST /seen {"macs": [...], "since": 0, "timeout": 25}
                   a long poll: the sightings (hear.py) of these MACs after cursor
                   `since`, as soon as one is heard or `timeout` (at most 25 s) runs
                   out: {cursor, sightings: [{mac, ip, kind, ago_s}]}. It registers the
                   MACs as watched (only registered MACs are kept, and a registration
                   lapses a minute after the poll that renewed it). It never takes the
                   one-check lock. Each answer carries the listener's health,
                   {frames_seen, last_frame_ago_s}. 503 when the listener can't hear
                   the LAN (no CAP_NET_RAW, no home network found at start, the
                   listener process gone); 429 past hear.MAX_WATCHED registered MACs.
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

import hear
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
# The uid the server runs as once the packet socket is open (the api's, for lanwatch.token),
# and the listener's own, so neither can read, signal or trace the other's process.
RUN_AS_UID = 1000
LISTEN_AS_UID = 1001
# Long polls held at once: the watch holds one and a debug session another; past this a
# poll is a 429 rather than a thread more (the compose file caps the container's threads).
MAX_POLLS = 4
_polls = threading.BoundedSemaphore(MAX_POLLS)
_sightings = hear.Sightings()
# Why the listener isn't hearing, or None while it is.
_deaf: str | None = "the listener hasn't started"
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
    /healthz reads nothing but whether the listener hears, so Docker's probe needs no
    token."""
    if method == "GET" and path == "/healthz":
        return healthz()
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


def _macs(raw: object) -> list[str] | None:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_MACS:
        return None
    macs: list[str] = []
    for m in raw:
        mac = lan.normal_mac(m)
        if mac is None:
            return None
        if mac not in macs:
            macs.append(mac)
    return macs


def _seen_now(macs: list[str], since: int, timeout: float) -> dict[str, Any] | None:
    """The real listener's answer, or None when it isn't hearing."""
    if _deaf is not None:
        return None
    return _sightings.wait(macs, since, timeout)


def seen_route(
    req: dict[str, Any],
    seen: Callable[[list[str], int, float], dict[str, Any] | None] = _seen_now,
) -> Reply:
    macs = _macs(req.get("macs"))
    if macs is None:
        return _json(400, {"error": f"macs must be 1 to {MAX_MACS} hardware addresses"})
    since = req.get("since", 0)
    if isinstance(since, bool) or not isinstance(since, int) or since < 0:
        return _json(400, {"error": "since must be the cursor of the last answer, or 0"})
    timeout = req.get("timeout", hear.MAX_WAIT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout != timeout:
        return _json(400, {"error": "timeout must be a number of seconds"})
    if not _polls.acquire(blocking=False):
        return _json(429, {"error": "too many polls are waiting already"})
    try:
        answer = seen(macs, since, min(hear.MAX_WAIT_S, max(0.0, float(timeout))))
    except hear.Crowded:
        return _json(429, {"error": f"more than {hear.MAX_WATCHED} devices are registered"})
    finally:
        _polls.release()
    if answer is None:
        return _json(503, {"error": f"the listener can't hear the LAN: {_deaf}"})
    return _json(200, answer)


def route(
    method: str,
    path: str,
    body: bytes,
    check: Callable[..., dict[str, Any]] = lan.presence,
    look: Callable[[], dict[str, Any]] = lan.discover,
    seen: Callable[[list[str], int, float], dict[str, Any] | None] = _seen_now,
) -> Reply:
    if method != "POST" or path not in ("/presence", "/discover", "/seen"):
        return _json(404, {"error": "no such route"})
    try:
        req = json.loads(body or b"{}")
    except ValueError:
        return _json(400, {"error": "body must be JSON"})
    if not isinstance(req, dict):
        return _json(400, {"error": "body must be a JSON object"})
    if path == "/discover":
        return _one_at_a_time(look)
    if path == "/seen":
        return seen_route(req, seen)
    raw = req.get("macs")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_MACS:
        return _json(400, {"error": f"macs must be a list of 1 to {MAX_MACS} addresses"})
    macs = _macs(raw)
    if macs is None:
        return _json(400, {"error": "each mac must be a hardware address like aa:bb:cc:dd:ee:ff"})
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


def start_ear(
    lan_of: Callable[[], lan.Lan | None] = lan.find_lan,
    opener: Callable[[], Any] = hear.open_ear,
) -> tuple[Any, str | None]:
    """The listener's socket, or None and why. Called while the process still holds
    CAP_NET_RAW, before drop_privileges. Any failure here is a listener that can't hear,
    never a sidecar that won't start: the probes don't need it."""
    try:
        found = lan_of()
    except Exception as exc:  # noqa: BLE001 - the reason is all a deaf listener needs
        return None, f"couldn't look the home network up: {exc!r}"
    if found is None:
        return None, "no home network found when the sidecar started"
    try:
        return opener(), None
    except PermissionError:
        return None, "no CAP_NET_RAW (the compose file grants it to this service)"
    except OSError as exc:
        return None, f"couldn't open the packet socket: {exc}"


def _status_fields(status_path: str) -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        with open(status_path) as f:
            for row in f:
                name, _, value = row.partition(":")
                if name in ("CapPrm", "CapEff", "CapAmb"):
                    out[name] = int(value.split()[0], 16)
    except (OSError, ValueError, IndexError):
        return {}
    return out


def cap_eff(status_path: str = "/proc/self/status") -> int | None:
    return _status_fields(status_path).get("CapEff")


def _unprivileged(status_path: str, forbid: int | None) -> bool:
    caps = _status_fields(status_path)
    uids, gids = os.getresuid(), os.getresgid()
    return (
        0 not in uids
        and 0 not in gids
        and (forbid is None or forbid not in uids)
        and all(caps.get(k) == 0 for k in ("CapPrm", "CapEff", "CapAmb"))
    )


def drop_privileges(
    uid: int = RUN_AS_UID,
    status_path: str = "/proc/self/status",
    *,
    forbid: int | None = None,
) -> None:
    """Root becomes `uid` (and gid `uid`, no other groups) for good, which clears every
    capability. Then, whoever it started as, it checks: no real, effective or saved uid
    or gid of 0, none equal to `forbid` (the listener must not share the server's uid), and
    no capability in the permitted, effective or ambient set. Otherwise it refuses to go on
    (SystemExit)."""
    if os.geteuid() == 0:
        try:
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)
        except PermissionError as exc:
            raise SystemExit(
                f"[lanwatch] started as root without CAP_SETUID/CAP_SETGID, so it can't"
                f" drop to uid {uid}: {exc}"
            ) from exc
        if os.getresuid() != (uid, uid, uid) or os.getresgid() != (uid, uid, uid):
            raise SystemExit(f"[lanwatch] an id survived the drop to {uid}; refusing to go on")
        if os.getgroups():
            raise SystemExit("[lanwatch] a group survived the drop; refusing to go on")
    if not _unprivileged(status_path, forbid):
        raise SystemExit("[lanwatch] root, a capability or the wrong uid; refusing to go on")


def _listener_child(ear: Any, conn: Any, server_pid: int) -> None:
    """The forked listener: drop to its own uid before reading a single frame, then listen
    until the server goes. Never returns: it must not run the server's code."""
    code = 1
    try:
        drop_privileges(LISTEN_AS_UID, forbid=RUN_AS_UID)
        ear.settimeout(1.0)
        hear.listen(ear, conn.send, lan.find_lan, alive=lambda: os.getppid() == server_pid)
        code = 0
    except BaseException as exc:  # noqa: BLE001 - it exits either way; the log says why
        print(f"[lanwatch] the listener stopped: {exc!r}", flush=True)
    finally:
        os._exit(code)


def spawn_listener(
    ear: Any,
    fork: Callable[[], int] = os.fork,
    child: Callable[[Any, Any, int], None] = _listener_child,
    exit_: Callable[[int], Any] = os._exit,
) -> tuple[Any, int]:
    """Fork the listener with the packet socket and return the server's end of their
    socketpair and the child's pid. The server closes its copy of the packet socket here.
    The child's branch can't be left: whatever `child` does, returning or raising, it ends
    in `exit_`, so the forked copy never goes on to run the server."""
    server_end, listener_end = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    parent = os.getpid()
    try:
        pid = fork()
    except BaseException:
        server_end.close()
        listener_end.close()
        raise
    if pid == 0:
        try:
            server_end.close()
            child(ear, listener_end, parent)
        finally:
            exit_(1)
    ear.close()
    listener_end.close()
    return server_end, pid


def start_listener(
    ear: Any, why: str | None, spawn: Callable[[Any], tuple[Any, int]] = spawn_listener
) -> tuple[Any, int | None, str | None]:
    """(the server's end of the socketpair, the listener's pid, why it can't hear). A fork
    or socketpair that fails is a deaf listener, its packet socket closed, not a sidecar
    that won't start."""
    if ear is None:
        return None, None, why
    try:
        conn, pid = spawn(ear)
    except OSError as exc:
        ear.close()
        return None, None, f"couldn't start the listener: {exc}"
    return conn, pid, None


def healthz() -> Reply:
    """Up is 200 either way: a deaf listener is not a reason for Docker to call the server
    unhealthy (the probes still work). The body says which, for Ops → Services; the listener
    can't be restarted in place (its socket can't be reopened without root), so a container
    restart is what brings it back."""
    return _json(200, {"ok": True, "listener": "deaf" if _deaf is not None else "hearing"})


def hear_from(conn: Any, pid: int | None, waitpid: Callable[[int, int], Any] = os.waitpid) -> None:
    """The server's thread reading the listener's sightings. When it ends, for any reason
    (the child exited, a read failed), the listener is deaf, and /seen says so."""
    global _deaf
    try:
        hear.receive(conn, _sightings)
    except Exception as exc:  # noqa: BLE001 - the reason is the deaf state
        _deaf = f"the listener stopped: {exc!r}"
    else:
        _deaf = "the listener stopped"
    finally:
        conn.close()
        if pid is not None:
            try:
                waitpid(pid, 0)
            except ChildProcessError:
                pass
    print(f"[lanwatch] not hearing the LAN: {_deaf}", flush=True)


def main() -> None:
    global _deaf
    address = bridge_address()
    if address is None:
        raise SystemExit("[lanwatch] no docker0 address: nowhere to listen")
    conn, pid, why = start_listener(*start_ear())
    drop_privileges()
    _deaf = why
    if conn is not None:
        _deaf = None
        threading.Thread(target=hear_from, args=(conn, pid), daemon=True).start()
        print("[lanwatch] hearing ARP and DHCP requests for watched devices", flush=True)
    else:
        print(f"[lanwatch] not hearing the LAN: {_deaf}", flush=True)
    print(f"[lanwatch] listening on {address}:{PORT}", flush=True)
    serve(address)


if __name__ == "__main__":
    main()
