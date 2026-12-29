"""Hearing a watched device rejoin the Wi-Fi, without asking it (docs/plans/LAN_DEVICES_PLAN.md
L5).

The owner, 2026-12-29: "when a network device goes online, it starts broadcasting a bunch of
stuff … that should just be scriptable". A phone joining the Wi-Fi asks for an address
(DHCP DISCOVER or REQUEST, broadcast to UDP 67) and announces or probes for it over ARP
(a gratuitous ARP, an ARP probe, an ARP request for the gateway). Each of those carries its
MAC, so hearing one is hearing that device arrive, a second or so after it associates.

How it listens: one AF_PACKET socket on the LAN interface (that is what needs CAP_NET_RAW),
with a classic BPF filter attached in the kernel (SO_ATTACH_FILTER) that passes ARP and IPv4
UDP to port 67 only. Nothing else on the LAN reaches this process at all: no web traffic, no
DNS, nothing a device says once it has its address.

Privacy is decided here, as in lan.py: a frame from a MAC the backend hasn't registered as
watched is dropped in the read loop, before anything is kept or logged. For a registered
MAC, only its latest sighting is kept (its MAC, the address it asked for or announced, what
kind of frame it was, and when), in memory, and only while the registration is fresh: the
backend renews it with each long poll, so a watch that stops asking (location sharing
paused, the api down) stops being remembered a minute later. Nothing is written anywhere.
"""

from __future__ import annotations

import ctypes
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
    ciaddr = frame[bootp + 12 : bootp + 16]
    return Heard(_mac(frame[bootp + 28 : bootp + 34]), ip or _ip(ciaddr), kind)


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


class Sightings:
    """The latest sighting of each registered MAC, and a way to wait for the next.

    `seq` counts sightings kept; a poll names the last one it saw (`since`), so a sighting
    between two polls is never missed. Only registered MACs are kept, and a registration
    lapses REGISTRATION_GRACE_S after the poll that last renewed it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._cond = threading.Condition()
        self._watched: dict[str, float] = {}
        self._latest: dict[str, tuple[int, Heard, float]] = {}
        self._seq = 0

    def register(self, macs: Iterable[str], hold_s: float) -> None:
        until = self._clock() + hold_s + REGISTRATION_GRACE_S
        with self._cond:
            for m in macs:
                self._watched[m] = max(until, self._watched.get(m, 0.0))
            self._lapse()

    def _lapse(self) -> None:
        now = self._clock()
        for m in [m for m, until in self._watched.items() if until <= now]:
            del self._watched[m]
            self._latest.pop(m, None)

    def heard(self, h: Heard) -> bool:
        """Keep a sighting if its MAC is registered; anything else is forgotten here."""
        with self._cond:
            if self._watched.get(h.mac, 0.0) <= self._clock():
                return False
            self._seq += 1
            self._latest[h.mac] = (self._seq, h, self._clock())
            self._cond.notify_all()
            return True

    def _after(self, macs: set[str], since: int) -> list[tuple[int, Heard, float]]:
        return sorted(
            (v for m, v in self._latest.items() if m in macs and v[0] > since),
            key=lambda v: v[0],
        )

    def wait(self, macs: list[str], since: int, timeout: float) -> dict[str, Any]:
        """The sightings of `macs` after `since`, as soon as there is one or `timeout` runs
        out. A `since` past the count (the sidecar restarted) starts over from nothing."""
        want = set(macs)
        timeout = min(MAX_WAIT_S, max(0.0, timeout))
        self.register(want, timeout)
        with self._cond:
            if since > self._seq:
                since = 0
            self._cond.wait_for(lambda: bool(self._after(want, since)), timeout=timeout)
            now = self._clock()
            found = self._after(want, since)
            return {
                "ok": True,
                "cursor": self._seq,
                "sightings": [
                    {"mac": h.mac, "ip": h.ip, "kind": h.kind, "ago_s": round(now - at, 3)}
                    for _, h, at in found
                ],
            }


def open_ear(iface: str) -> socket.socket:
    """The raw socket, filtered before it is bound, so not one unfiltered frame is queued
    on it. Raises PermissionError without CAP_NET_RAW."""
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
    try:
        prog = bpf_bytes()
        buf = ctypes.create_string_buffer(prog, len(prog))
        fprog = struct.pack("HP", len(BPF_PROGRAM), ctypes.addressof(buf))
        s.setsockopt(socket.SOL_SOCKET, SO_ATTACH_FILTER, fprog)
        s.bind((iface, ETH_P_ALL))
    except BaseException:
        s.close()
        raise
    return s


def listen(ear: Any, sightings: Sightings, stop: threading.Event | None = None) -> None:
    """Read the filtered frames forever, keeping only registered MACs' sightings."""
    while stop is None or not stop.is_set():
        try:
            frame, addr = ear.recvfrom(SNAP_BYTES)
        except OSError:
            if stop is not None and stop.is_set():
                return
            time.sleep(1.0)
            continue
        if len(addr) > 2 and addr[2] == PACKET_OUTGOING:
            continue
        h = parse_frame(frame)
        if h is not None:
            sightings.heard(h)
