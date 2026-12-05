"""Finding JStream on the house network: one DNS-SD query for `_jstream._tcp.local`.

JStream announces its network listener as `<host name>._jstream._tcp.local` (PTR, SRV with
the port and `.local` name, TXT `v=1`) and no address record: a device connects to the
address the answer came from, which JStream's gate accepts as the address the connection
arrived on. The query is sent from an ephemeral port, a one-shot "legacy" query
(RFC 6762 §6.7), which JStream also answers straight back to the asker, so `recvfrom`
names the address with no need to share port 5353 with the host's own responder.

It lives in this sidecar because it is the stock stack's host-networked one: multicast never
reaches the api's bridge network. Finding JStream trusts nothing; the api pins the
certificate it sees when JStream's owner taps Allow.
"""

from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass

SERVICE = "_jstream._tcp.local"
GROUP = ("224.0.0.251", 5353)
TYPE_A = 1
TYPE_PTR = 12
TYPE_SRV = 33
CLASS_IN = 1
# A name is walked through at most this many compression pointers: a hostile datagram
# that loops its pointers costs a bounded number of steps.
MAX_POINTERS = 16


class Malformed(ValueError):
    """A datagram that is not a DNS message this reader can walk."""


@dataclass(frozen=True)
class Record:
    name: str
    rtype: int
    data: object


@dataclass(frozen=True)
class Found:
    name: str
    host: str
    port: int
    hostname: str


def query_packet(service: str = SERVICE) -> bytes:
    """One question, PTR IN for `service`, with id 0 and no flags."""
    qname = b"".join(
        bytes([len(label)]) + label.encode() for label in service.split(".")
    )
    return struct.pack("!6H", 0, 0, 1, 0, 0, 0) + qname + b"\x00" + struct.pack(
        "!2H", TYPE_PTR, CLASS_IN
    )


def _name(packet: bytes, offset: int) -> tuple[str, int]:
    """The name at `offset` and the offset just past it in the record."""
    labels: list[str] = []
    end = -1
    for _ in range(MAX_POINTERS + 1):
        while True:
            if offset >= len(packet):
                raise Malformed("name runs past the datagram")
            length = packet[offset]
            if length & 0xC0 == 0xC0:
                if offset + 1 >= len(packet):
                    raise Malformed("pointer runs past the datagram")
                if end < 0:
                    end = offset + 2
                offset = ((length & 0x3F) << 8) | packet[offset + 1]
                break
            if length == 0:
                return ".".join(labels), (end if end >= 0 else offset + 1)
            label = packet[offset + 1 : offset + 1 + length]
            if len(label) != length:
                raise Malformed("label runs past the datagram")
            labels.append(label.decode("utf-8", errors="replace"))
            offset += 1 + length
    raise Malformed("too many compression pointers")


def parse(packet: bytes) -> list[Record]:
    """The answer, authority and additional records of a response. Questions are skipped."""
    if len(packet) < 12:
        raise Malformed("shorter than a DNS header")
    _id, flags, qd, an, ns, ar = struct.unpack("!6H", packet[:12])
    if not flags & 0x8000:
        return []
    offset = 12
    for _ in range(qd):
        _, offset = _name(packet, offset)
        offset += 4
    records: list[Record] = []
    for _ in range(an + ns + ar):
        name, offset = _name(packet, offset)
        if offset + 10 > len(packet):
            raise Malformed("record header runs past the datagram")
        rtype, _rclass, _ttl, rdlength = struct.unpack(
            "!2HIH", packet[offset : offset + 10]
        )
        start = offset + 10
        offset = start + rdlength
        if offset > len(packet):
            raise Malformed("record data runs past the datagram")
        data: object = None
        if rtype == TYPE_PTR:
            data = _name(packet, start)[0]
        elif rtype == TYPE_SRV and rdlength >= 7:
            _prio, _weight, port = struct.unpack("!3H", packet[start : start + 6])
            data = (port, _name(packet, start + 6)[0])
        elif rtype == TYPE_A and rdlength == 4:
            data = socket.inet_ntoa(packet[start : start + 4])
        if data is not None:
            records.append(Record(name, rtype, data))
    return records


class Collector:
    """Pieces answers together across datagrams, as the Stream Deck plugin does: a PTR names
    an instance, its SRV gives the port and target, an A record the target's address; an
    instance whose address never arrives uses the address its answer came from.

    Everything is keyed by the SENDER as well: anyone on the LAN can answer, so two senders
    claiming one name are listed as two (the api then asks the owner which), and an A
    record counts only from the host that sent the SRV it resolves. Without that, a forged
    A record or a later SRV could quietly point the real JStream's name somewhere else."""

    def __init__(self) -> None:
        self._instances: set[tuple[str, str]] = set()
        self._display: dict[str, str] = {}
        self._srv: dict[tuple[str, str], tuple[int, str]] = {}
        self._addresses: dict[tuple[str, str], str] = {}

    def add(self, records: list[Record], sender: str) -> None:
        suffix = "." + SERVICE
        for r in records:
            name = r.name.lower()
            if r.rtype == TYPE_PTR and name == SERVICE and isinstance(r.data, str):
                self._display.setdefault(r.data.lower(), r.data)
                self._instances.add((r.data.lower(), sender))
            elif r.rtype == TYPE_SRV and name.endswith(suffix):
                port, target = r.data  # type: ignore[misc]
                self._display.setdefault(name, r.name)
                self._srv[(name, sender)] = (int(port), str(target))
                self._instances.add((name, sender))
            elif r.rtype == TYPE_A and isinstance(r.data, str):
                self._addresses[(name, sender)] = r.data

    def found(self) -> list[Found]:
        out: dict[tuple[str, str, int], Found] = {}
        for instance, sender in self._instances:
            srv = self._srv.get((instance, sender))
            if srv is None or srv[0] <= 0:
                continue
            port, target = srv
            host = self._addresses.get((target.lower(), sender), sender)
            label = label_of(self._display.get(instance, instance))
            out[(label, host, port)] = Found(label, host, port, label_of(target))
        return sorted(out.values(), key=lambda f: (f.name.lower(), f.host, f.port))


def label_of(name: str) -> str:
    """A name as it may be shown: the service suffix off, printable, one label's length.
    Whoever answered the query chose it."""
    bare = name.removesuffix("." + SERVICE)
    printable = "".join(c for c in bare if c.isprintable())
    return " ".join(printable.split())[:63]


def discover(wait_s: float = 2.5, sock: socket.socket | None = None) -> list[Found]:
    """Ask twice and gather what answers within `wait_s`. Never raises: no network or
    nothing found is an empty list."""
    own = sock is None
    try:
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            sock.bind(("0.0.0.0", 0))
        collect = Collector()
        question = query_packet()
        deadline = time.monotonic() + wait_s
        asked_again = False
        sock.sendto(question, GROUP)
        while (left := deadline - time.monotonic()) > 0:
            if not asked_again and left < wait_s / 2:
                sock.sendto(question, GROUP)
                asked_again = True
            sock.settimeout(min(left, wait_s / 4))
            try:
                packet, (sender, _port) = sock.recvfrom(9000)
            except TimeoutError:
                continue
            try:
                collect.add(parse(packet), sender)
            except Malformed:
                continue
        return collect.found()
    except OSError:
        return []
    finally:
        if own and sock is not None:
            sock.close()
