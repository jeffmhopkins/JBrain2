"""Hearing a watched device rejoin the Wi-Fi, without asking it (docs/plans/LAN_DEVICES_PLAN.md
L5).

The owner, 2026-12-29: "when a network device goes online, it starts broadcasting a bunch of
stuff … that should just be scriptable". A phone joining the Wi-Fi asks for an address
(DHCP DISCOVER or REQUEST, broadcast to UDP 67) and announces or probes for it over ARP
(a gratuitous ARP, an ARP probe, an ARP request for the gateway). Each of those carries its
MAC, so hearing one is hearing that device arrive, a second or so after it associates.

How it listens: one AF_PACKET socket (that is what needs CAP_NET_RAW), with a classic BPF
filter attached in the kernel (SO_ATTACH_FILTER) that passes ARP and IPv4 UDP to port 67
only, and then locked (SO_LOCK_FILTER), so nothing holding the socket can swap or remove it.
Nothing else on the LAN reaches the listener at all: no web traffic, no DNS, nothing a
device says once it has its address. The socket is bound to every interface, under that
filter, and a frame counts only if it came in on the LAN interface as it is found now
(looked up again every LAN_LOOK_S), so a box whose Wi-Fi reconnects as another interface
is still heard, and the docker bridges' ARP never is.

Who holds it (server.py): a child process of its own, forked before the server drops
root, that becomes another uid (LISTEN_AS_UID) and does nothing but read the filtered
frames, parse them with the bounded code below, and pass each sighting to the server over a
socketpair (`listen`). The server that answers requests holds no raw socket (`receive`).

A frame counts only when it is the device's own: an ARP frame whose Ethernet source is the
sender it names, a DHCP request whose Ethernet source is its client (unless a relay sent
it on). An access point answering ARP for a dozing client (proxy ARP) sends that client's
address from its own MAC, which is not the client arriving.

Privacy is decided here, as in lan.py: a sighting of a MAC the backend hasn't registered as
watched is dropped by `Sightings.heard`, the moment the server gets it from the listener,
before anything is kept or logged. For a registered
MAC, only its latest sighting is kept (its MAC, the address it asked for or announced, what
kind of frame it was, and when), in memory, and only while the registration is fresh: the
backend renews it with each long poll, so a watch that stops asking (location sharing
paused, the api down) stops being remembered a minute later. Nothing is written anywhere.
"""

from __future__ import annotations

import ctypes
import ipaddress
import json
import os
import re
import socket
import struct
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

ETH_P_ALL = 0x0003
ETH_P_ARP = 0x0806
ETH_P_IP = 0x0800
SO_ATTACH_FILTER = 26
SO_LOCK_FILTER = 44
# sockaddr_ll's pkttype: a frame this host sent, which is never a device arriving.
PACKET_OUTGOING = 4
DHCP_SERVER_PORT = 67
DHCP_MAGIC = b"\x63\x82\x53\x63"
DHCP_TYPES = {1: "dhcp-discover", 3: "dhcp-request", 8: "dhcp-inform"}
# Long enough for any DHCP request a phone sends (options included), short of a jumbo frame.
SNAP_BYTES = 1600
# A registration lives this long past the poll that made it: a backend that stops asking
# stops having anything remembered for it.
REGISTRATION_GRACE_S = 30.0
MAX_WAIT_S = 25.0
# MACs registered at once. The watch registers its offline devices (at most a few dozen)
# and a debug session the owner's own; past this a poll is a 429, not a bigger table.
MAX_WATCHED = 256
# How often the listener looks the LAN interface up again, and reports its frame count.
LAN_LOOK_S = 60.0
REPORT_EVERY_S = 5.0
# A message from the listener to the server is one small JSON object; bigger is not one.
MESSAGE_MAX = 512
MAC_FORM = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
KINDS = frozenset(
    {"arp-probe", "arp-announce", "arp-request", "arp-reply", "dhcp", *DHCP_TYPES.values()}
)

# The kernel's filter: ARP, or an unfragmented IPv4 UDP datagram to port 67. As tcpdump -dd
# would print "arp or (udp dst port 67)", restricted to IPv4. Each is (code, jt, jf, k).
BPF_PROGRAM: tuple[tuple[int, int, int, int], ...] = (
    (0x28, 0, 0, 12),  # ldh [12]                  ethertype
    (0x15, 8, 0, ETH_P_ARP),  # jeq ARP              -> accept
    (0x15, 0, 8, ETH_P_IP),  # jeq IPv4, else        -> drop
    (0x30, 0, 0, 23),  # ldb [23]                  IP protocol
    (0x15, 0, 6, 17),  # jeq UDP, else             -> drop
    (0x28, 0, 0, 20),  # ldh [20]                  flags and fragment offset
    (0x45, 4, 0, 0x1FFF),  # jset fragment         -> drop
    (0xB1, 0, 0, 14),  # ldxb 4*([14]&0xf)         IP header length
    (0x48, 0, 0, 16),  # ldh [x+16]                UDP destination port
    (0x15, 0, 1, DHCP_SERVER_PORT),  # jeq 67, else -> drop
    (0x06, 0, 0, SNAP_BYTES),  # ret accept
    (0x06, 0, 0, 0),  # ret drop
)


def bpf_bytes(program: Iterable[tuple[int, int, int, int]] = BPF_PROGRAM) -> bytes:
    """The filter as the kernel's array of struct sock_filter."""
    return b"".join(struct.pack("=HBBI", *ins) for ins in program)


@dataclass(frozen=True)
class Heard:
    mac: str
    ip: str | None
    kind: str


def _mac(raw: bytes) -> str:
    return ":".join(f"{b:02x}" for b in raw)


def _ip(raw: bytes) -> str | None:
    return None if raw == b"\0\0\0\0" else socket.inet_ntoa(raw)


def parse_arp(frame: bytes) -> Heard | None:
    if len(frame) < 42:
        return None
    htype, ptype, hlen, plen, op = struct.unpack("!HHBBH", frame[14:22])
    if htype != 1 or ptype != ETH_P_IP or hlen != 6 or plen != 4:
        return None
    sha, spa, tpa = frame[22:28], frame[28:32], frame[38:42]
    if frame[6:12] != sha:
        return None
    if spa == b"\0\0\0\0":
        kind = "arp-probe"
    elif spa == tpa:
        kind = "arp-announce"
    elif op == 1:
        kind = "arp-request"
    elif op == 2:
        kind = "arp-reply"
    else:
        return None
    return Heard(_mac(sha), _ip(spa), kind)


def _dhcp_options(raw: bytes) -> dict[int, bytes]:
    out: dict[int, bytes] = {}
    i = 0
    while i < len(raw):
        code = raw[i]
        if code == 255:
            break
        if code == 0:
            i += 1
            continue
        if i + 1 >= len(raw):
            break
        size = raw[i + 1]
        out.setdefault(code, raw[i + 2 : i + 2 + size])
        i += 2 + size
    return out


def parse_dhcp(frame: bytes) -> Heard | None:
    if len(frame) < 34 or frame[14] >> 4 != 4:
        return None
    ihl = (frame[14] & 0x0F) * 4
    bootp = 14 + ihl + 8
    if len(frame) < bootp + 240 or frame[23] != 17:
        return None
    dport = struct.unpack("!H", frame[14 + ihl + 2 : 14 + ihl + 4])[0]
    op, htype, hlen = frame[bootp], frame[bootp + 1], frame[bootp + 2]
    if dport != DHCP_SERVER_PORT or op != 1 or htype != 1 or hlen != 6:
        return None
    if frame[bootp + 236 : bootp + 240] != DHCP_MAGIC:
        return None
    opts = _dhcp_options(frame[bootp + 240 :])
    msg = opts.get(53)
    kind = DHCP_TYPES.get(msg[0], "dhcp") if msg else "dhcp"
    requested = opts.get(50)
    ip = _ip(requested) if requested is not None and len(requested) == 4 else None
    ciaddr, giaddr = frame[bootp + 12 : bootp + 16], frame[bootp + 24 : bootp + 28]
    chaddr = frame[bootp + 28 : bootp + 34]
    if giaddr == b"\0\0\0\0" and frame[6:12] != chaddr:
        return None
    return Heard(_mac(chaddr), ip or _ip(ciaddr), kind)


def parse_frame(frame: bytes) -> Heard | None:
    """What a frame the filter passed says about who sent it, or None."""
    if len(frame) < 14:
        return None
    kind = struct.unpack("!H", frame[12:14])[0]
    if kind == ETH_P_ARP:
        return parse_arp(frame)
    if kind == ETH_P_IP:
        return parse_dhcp(frame)
    return None


class Crowded(Exception):
    """More MACs than MAX_WATCHED would be registered."""


class Sightings:
    """The latest sighting of each registered MAC, and a way to wait for the next.

    `seq` counts sightings kept; a poll names the last one it saw (`since`), so a sighting
    between two polls is never missed. Only registered MACs are kept, and a registration
    lapses REGISTRATION_GRACE_S after the poll that last renewed it. It also holds the
    listener's own health (how many frames it has heard, and when the last one came), which
    each answer carries, so a listener gone quiet can't pass for one hearing nothing new."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._cond = threading.Condition()
        self._watched: dict[str, float] = {}
        self._latest: dict[str, tuple[int, Heard, float]] = {}
        self._seq = 0
        self._frames = 0
        self._last_frame: float | None = None

    def register(self, macs: Iterable[str], hold_s: float) -> None:
        """Raises Crowded, registering none of them, past MAX_WATCHED."""
        with self._cond:
            self._lapse()
            want = set(macs)
            if len(self._watched.keys() | want) > MAX_WATCHED:
                raise Crowded
            until = self._clock() + hold_s + REGISTRATION_GRACE_S
            for m in want:
                self._watched[m] = max(until, self._watched.get(m, 0.0))

    def _lapse(self) -> None:
        now = self._clock()
        for m in [m for m, until in self._watched.items() if until <= now]:
            del self._watched[m]
            self._latest.pop(m, None)

    def heard(self, h: Heard) -> bool:
        """Keep a sighting if its MAC is registered; anything else is forgotten here."""
        with self._cond:
            self._lapse()
            if h.mac not in self._watched:
                return False
            self._seq += 1
            self._latest[h.mac] = (self._seq, h, self._clock())
            self._cond.notify_all()
            return True

    def frames(self, count: int, ago_s: float | None) -> None:
        """The listener's report: frames heard on the LAN so far, and how long ago the last."""
        with self._cond:
            self._frames = count
            self._last_frame = None if ago_s is None else self._clock() - ago_s

    def _after(self, macs: set[str], since: int) -> list[tuple[int, Heard, float]]:
        return sorted(
            (v for m, v in self._latest.items() if m in macs and v[0] > since),
            key=lambda v: v[0],
        )

    def wait(self, macs: list[str], since: int, timeout: float) -> dict[str, Any]:
        """The sightings of `macs` after `since`, as soon as there is one or `timeout` runs
        out. A `since` past the count (the sidecar restarted) starts over from nothing.
        Raises Crowded past MAX_WATCHED."""
        want = set(macs)
        timeout = min(MAX_WAIT_S, max(0.0, timeout))
        self.register(want, timeout)
        with self._cond:
            if since > self._seq:
                since = 0
            self._cond.wait_for(lambda: bool(self._after(want, since)), timeout=timeout)
            self._lapse()
            now = self._clock()
            found = self._after(want, since)
            last = self._last_frame
            return {
                "ok": True,
                "cursor": self._seq,
                "sightings": [
                    {"mac": h.mac, "ip": h.ip, "kind": h.kind, "ago_s": round(now - at, 3)}
                    for _, h, at in found
                ],
                "listener": {
                    "frames_seen": self._frames,
                    "last_frame_ago_s": None if last is None else round(now - last, 3),
                },
            }


def _bind_every_interface(fd: int) -> None:
    """bind(2) with sll_ifindex 0, every interface, which Python's own bind can't say (it
    takes an interface name and refuses an empty one)."""
    addr = struct.pack(
        "=HHiHBB8s", socket.AF_PACKET, socket.htons(ETH_P_ALL), 0, 0, 0, 0, b""
    )
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.bind(fd, addr, len(addr)) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def open_ear(
    make: Callable[[], Any] = lambda: socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0),
    bind: Callable[[int], None] = _bind_every_interface,
) -> Any:
    """The raw socket: filtered and the filter locked before it is bound, so not one
    unfiltered frame is queued on it and nothing holding it can change what it passes.
    Raises PermissionError without CAP_NET_RAW."""
    s = make()
    try:
        prog = bpf_bytes()
        buf = ctypes.create_string_buffer(prog, len(prog))
        fprog = struct.pack("HP", len(BPF_PROGRAM), ctypes.addressof(buf))
        s.setsockopt(socket.SOL_SOCKET, SO_ATTACH_FILTER, fprog)
        s.setsockopt(socket.SOL_SOCKET, SO_LOCK_FILTER, 1)
        bind(s.fileno())
    except BaseException:
        s.close()
        raise
    return s


def _on_lan(h: Heard, network: ipaddress.IPv4Network) -> Heard:
    """A sighting's address only if it is on the LAN: a phone asking for its last network's
    address is still that phone arriving, but that address is not one to probe."""
    if h.ip is not None and ipaddress.IPv4Address(h.ip) not in network:
        return Heard(h.mac, None, h.kind)
    return h


def listen(
    ear: Any,
    send: Callable[[bytes], Any],
    lan_of: Callable[[], Any],
    stop: threading.Event | None = None,
    clock: Callable[[], float] = time.monotonic,
    alive: Callable[[], bool] = lambda: True,
) -> None:
    """The listener's loop, in its own process: read the filtered frames, keep those that
    came in on the LAN interface from another host, and send each one's sighting (and every
    REPORT_EVERY_S the frame count) to the server. `ear` should have a timeout, so the loop
    looks the LAN up again and notices the server gone (`alive`) on a quiet network. An error
    sending (the server gone) ends it; a frame that won't parse is only skipped."""

    def look() -> Any:
        try:
            return lan_of()
        except Exception:  # noqa: BLE001 - a failed look hears nothing until the next
            return None

    home = look()
    looked = reported = clock()
    frames = 0
    last_frame: float | None = None
    while (stop is None or not stop.is_set()) and alive():
        now = clock()
        if now - looked >= LAN_LOOK_S:
            home, looked = look(), now
        if now - reported >= REPORT_EVERY_S:
            ago = None if last_frame is None else round(now - last_frame, 3)
            send(json.dumps({"frames": frames, "ago_s": ago}).encode())
            reported = now
        try:
            frame, addr = ear.recvfrom(SNAP_BYTES)
        except TimeoutError:
            continue
        except OSError:
            if stop is not None and stop.is_set():
                return
            time.sleep(1.0)
            continue
        if home is None or len(addr) < 3 or addr[0] != home.iface:
            continue
        if addr[2] == PACKET_OUTGOING:
            continue
        frames += 1
        last_frame = clock()
        try:
            h = parse_frame(frame)
            if h is not None:
                h = _on_lan(h, home.network)
        except Exception:  # noqa: BLE001, S112 - one odd frame must not end the listening
            continue
        if h is not None:
            send(json.dumps({"heard": [h.mac, h.ip, h.kind]}).encode())


def _message(raw: bytes) -> dict[str, Any] | None:
    try:
        msg = json.loads(raw)
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None


def _heard_from(value: object) -> Heard | None:
    """A sighting the listener sent, checked again here: the server trusts no more of the
    process reading the LAN than a MAC, an address on it, and a kind it knows."""
    if not isinstance(value, list) or len(value) != 3:
        return None
    mac, ip, kind = value
    if not isinstance(mac, str) or not MAC_FORM.fullmatch(mac) or kind not in KINDS:
        return None
    if ip is not None:
        try:
            ip = str(ipaddress.IPv4Address(ip))
        except ValueError:
            return None
    return Heard(mac, ip, kind)


def receive(conn: Any, sightings: Sightings) -> None:
    """The server's side: the listener's messages, until it goes (an empty read). A message
    that isn't one is skipped."""
    while True:
        try:
            raw = conn.recv(MESSAGE_MAX)
        except InterruptedError:
            continue
        if not raw:
            return
        try:
            msg = _message(raw)
            if msg is None:
                continue
            if "heard" in msg:
                h = _heard_from(msg["heard"])
                if h is not None:
                    sightings.heard(h)
            elif "frames" in msg:
                count, ago = msg["frames"], msg.get("ago_s")
                if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    continue
                if ago is None:
                    sightings.frames(count, None)
                elif isinstance(ago, int | float) and not isinstance(ago, bool):
                    if 0 <= ago < 1e9:
                        sightings.frames(count, float(ago))
        except Exception:  # noqa: BLE001, S112 - one bad message must not end the hearing
            continue
