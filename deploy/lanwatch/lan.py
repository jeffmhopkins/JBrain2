"""Whether chosen devices are on the home network right now, by their Wi-Fi address.

The kernel already knows who answers on the LAN: its neighbor table maps each address it
talked to onto the hardware (MAC) address that answered, with a state saying how recently
that was confirmed. So a check is two steps, neither needing a capability:

1. Nudge: one empty UDP datagram to each address on the LAN's subnet. The datagram itself
   goes nowhere useful (port 9, discard). What matters is that sending it makes the kernel
   ask "who has this address?", and re-ask an address it has heard from before (STALE ->
   DELAY -> PROBE). A device that is there answers that ARP even while it sleeps (phones
   hand ARP to the Wi-Fi chip), where it would ignore a ping.
2. Read the table back over netlink (RTM_GETNEIGH) once the kernel's probes have run out
   (`SETTLE_S`), and look up each MAC asked about.

Matching on the MAC rather than the IP is what survives the router handing a phone a new
address. A phone's private Wi-Fi address stays the same per network, which is what makes
this work at all; nothing here tries to follow one that rotates.

Privacy is decided HERE, before anything leaves the sidecar: only the MACs asked about are
answered, and every other device on the LAN is reduced to a count. Nothing is stored.

`discover` is the one exception, and the only function here that names other devices: the
owner, picking a device to watch on the Home network screen, asks for who is on the Wi-Fi
right now. It is acceptable because the owner starts it by hand, the answer is shown to them
once in a picker, and the box keeps no list of it, here or in the api. Its reverse lookups do
go through the home DNS, so they may show in AdGuard's query log.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import struct
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any

NETLINK_ROUTE = 0
RTM_NEWADDR, RTM_GETADDR = 20, 22
RTM_NEWNEIGH, RTM_GETNEIGH = 28, 30
NLM_F_REQUEST, NLM_F_DUMP = 0x1, 0x300
NLMSG_ERROR, NLMSG_DONE = 2, 3
IFA_ADDRESS, IFA_LOCAL = 1, 2
NDA_DST, NDA_LLADDR = 1, 2

# The kernel's NUD_* neighbor states.
STATES = {
    0x01: "incomplete",
    0x02: "reachable",
    0x04: "stale",
    0x08: "delay",
    0x10: "probe",
    0x20: "failed",
    0x40: "noarp",
    0x80: "permanent",
}
# Confirmed within the last ~15-45 s: the only state that counts as "there". A STALE entry
# is the kernel remembering an answer from minutes ago, and a PERMANENT one is a static
# entry someone typed, so neither says anything about now.
PRESENT = frozenset({"reachable"})

# A stale entry waits 5 s (delay_first_probe_time) then sends 3 probes 1 s apart
# (ucast_solicit); an unknown one sends 3 broadcasts 1 s apart. 10 s sees both through.
SETTLE_S = float(os.environ.get("LANWATCH_SETTLE_S", "10"))
# The second nudge re-asks anything still unanswered half way, for a device whose Wi-Fi
# chip missed the first round while it dozed.
RENUDGE_S = SETTLE_S / 2
# A /24. Every address swept leaves a neighbor entry for a minute, and past the kernel's
# gc_thresh2 (512, the whole table's) forced collection can evict the very entry a watched
# device is being judged on. A wider LAN is nudged only at the caller's hints.
MAX_SWEEP = 256
# ARPHRD_ETHER: Wi-Fi and wired alike. A VPN's tun/wg interface is not, and a default route
# through one must never turn the sweep into a sweep of the tunnel's far side.
ARPHRD_ETHER = 1
DISCARD_PORT = 9
# A reverse lookup the house's resolver doesn't answer quickly is dropped: the owner is
# waiting on the picker, which already took the ~10 s sweep.
NAME_BUDGET_S = 3.0
NAME_WORKERS = 16
NAME_MAX = 64
# One pool for the life of the sidecar: a lookup the resolver never answers holds its thread
# until the resolver gives up, and a pool per discover would let those pile up against the
# container's pids limit. Here they are capped at NAME_WORKERS, and queued ones are dropped.
_NAMES = ThreadPoolExecutor(max_workers=NAME_WORKERS, thread_name_prefix="lanwatch-name")


def normal_mac(value: object) -> str | None:
    """`aa:bb:cc:dd:ee:ff`, lower case, from the forms people paste (dashes, none, upper)."""
    if not isinstance(value, str):
        return None
    if len(value) > 32 or any(c not in "0123456789abcdefABCDEF:-. " for c in value):
        return None
    hexes = "".join(c for c in value.lower() if c in "0123456789abcdef")
    if len(hexes) != 12:
        return None
    return ":".join(hexes[i : i + 2] for i in range(0, 12, 2))


@dataclass(frozen=True)
class Lan:
    iface: str
    index: int
    address: str
    prefix: int

    @property
    def network(self) -> ipaddress.IPv4Network:
        return ipaddress.IPv4Network(f"{self.address}/{self.prefix}", strict=False)


@dataclass(frozen=True)
class Neighbor:
    ip: str
    mac: str
    state: str
    index: int


def _attrs(data: bytes) -> dict[int, bytes]:
    out: dict[int, bytes] = {}
    i = 0
    while i + 4 <= len(data):
        length, kind = struct.unpack_from("=HH", data, i)
        if length < 4 or i + length > len(data):
            break
        out[kind & 0x3FFF] = data[i + 4 : i + length]
        i += (length + 3) & ~3
    return out


def parse_dump(raw: bytes, want: int) -> tuple[list[bytes], bool]:
    """The payloads of each `want` message in one netlink read, and whether DONE came."""
    found: list[bytes] = []
    i = 0
    while i + 16 <= len(raw):
        length, kind = struct.unpack_from("=IH", raw, i)
        if length < 16 or i + length > len(raw):
            break
        if kind == NLMSG_DONE:
            return found, True
        if kind == NLMSG_ERROR:
            (err,) = struct.unpack_from("=i", raw, i + 16)
            if err:
                raise OSError(-err, "netlink refused the dump")
            return found, True
        if kind == want:
            found.append(raw[i + 16 : i + length])
        i += (length + 3) & ~3
    return found, False


def parse_neighbor(payload: bytes) -> Neighbor | None:
    if len(payload) < 12:
        return None
    family, _, _, index, state, _, _ = struct.unpack_from("=BBHiHBB", payload)
    if family != socket.AF_INET:
        return None
    attrs = _attrs(payload[12:])
    dst, ll = attrs.get(NDA_DST), attrs.get(NDA_LLADDR)
    if dst is None or len(dst) != 4 or ll is None or len(ll) != 6:
        return None
    return Neighbor(
        ip=socket.inet_ntoa(dst),
        mac=":".join(f"{b:02x}" for b in ll),
        state=STATES.get(state, f"0x{state:x}"),
        index=index,
    )


def parse_address(payload: bytes) -> tuple[int, str, int] | None:
    """(interface index, IPv4 address, prefix length) of one RTM_NEWADDR."""
    if len(payload) < 8:
        return None
    family, prefix, _, _, index = struct.unpack_from("=BBBBI", payload)
    if family != socket.AF_INET:
        return None
    attrs = _attrs(payload[8:])
    raw = attrs.get(IFA_LOCAL) or attrs.get(IFA_ADDRESS)
    if raw is None or len(raw) != 4:
        return None
    return index, socket.inet_ntoa(raw), prefix


def _dump(kind: int, want: int, body: bytes) -> list[bytes]:
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_ROUTE) as s:
        s.settimeout(5)
        s.bind((0, 0))
        header = struct.pack("=IHHII", 16 + len(body), kind, NLM_F_REQUEST | NLM_F_DUMP, 1, 0)
        s.send(header + body)
        out: list[bytes] = []
        while True:
            found, done = parse_dump(s.recv(1 << 16), want)
            out.extend(found)
            if done:
                return out


def neighbors() -> list[Neighbor]:
    body = struct.pack("=BBHiHBB", socket.AF_INET, 0, 0, 0, 0, 0, 0)
    return [n for p in _dump(RTM_GETNEIGH, RTM_NEWNEIGH, body) if (n := parse_neighbor(p))]


def default_iface(route_table: str = "/proc/net/route") -> str | None:
    """The interface the default route leaves by: the one the house's network is on."""
    try:
        with open(route_table) as f:
            rows = f.read().splitlines()[1:]
    except OSError:
        return None
    best: tuple[int, str] | None = None
    for row in rows:
        cols = row.split()
        if len(cols) < 8 or cols[1] != "00000000" or cols[7] != "00000000":
            continue
        try:
            metric = int(cols[6])
        except ValueError:
            continue
        if best is None or metric < best[0]:
            best = (metric, cols[0])
    return best[1] if best else None


def link_type(name: str, sys_net: str = "/sys/class/net") -> int | None:
    try:
        with open(f"{sys_net}/{name}/type") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def find_lan(
    iface: str | None = None, kind: Callable[[str], int | None] = link_type
) -> Lan | None:
    """The house's network: the default route's interface, if it is an Ethernet-type link
    (Wi-Fi counts) holding a private address. Anything else is not swept."""
    name = os.environ.get("LANWATCH_IFACE", "").strip() or iface or default_iface()
    if not name or kind(name) != ARPHRD_ETHER:
        return None
    try:
        index = socket.if_nametoindex(name)
    except OSError:
        return None
    body = struct.pack("=BBBBI", socket.AF_INET, 0, 0, 0, 0)
    for payload in _dump(RTM_GETADDR, RTM_NEWADDR, body):
        got = parse_address(payload)
        if got and got[0] == index:
            addr = ipaddress.IPv4Address(got[1])
            if addr.is_private and not addr.is_loopback:
                return Lan(iface=name, index=index, address=got[1], prefix=got[2])
    return None


def sweep_targets(lan: Lan, hints: Iterable[str], *, sweep: bool = True) -> list[str]:
    """Every host address on the LAN but the box's own, or only the hints (on a wide LAN,
    or when the caller asked for just those). A hint off the LAN's subnet is dropped: the
    nudge must never leave the house."""
    net = lan.network
    own = ipaddress.IPv4Address(lan.address)
    if sweep and net.num_addresses <= MAX_SWEEP:
        return [str(a) for a in net.hosts() if a != own]
    out: list[str] = []
    for h in hints:
        try:
            addr = ipaddress.IPv4Address(h)
        except ValueError:
            continue
        edges = (net.network_address, net.broadcast_address, own)
        if addr in net and addr not in edges and str(addr) not in out:
            out.append(str(addr))
    return out


def nudge(targets: Iterable[str]) -> int:
    sent = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setblocking(False)
        for ip in targets:
            try:
                s.sendto(b"", (ip, DISCARD_PORT))
                sent += 1
            except OSError:
                # A neighbor the kernel just gave up on refuses the send (EHOSTUNREACH);
                # its entry still says so when the table is read.
                continue
    return sent


def presence(
    macs: list[str],
    hints: list[str],
    *,
    lan_of: Callable[[], Lan | None] = find_lan,
    table: Callable[[], list[Neighbor]] = neighbors,
    send: Callable[[Iterable[str]], int] = nudge,
    sleep: Callable[[float], None] = time.sleep,
    sweep: bool = True,
    settle: float = SETTLE_S,
) -> dict[str, Any]:
    """`sweep=False` nudges only the hints: the every-minute check of devices whose
    address is known, which keeps ~250 ARP broadcasts a minute off the house's Wi-Fi (a
    broadcast wakes every dozing phone). The caller sweeps when a device isn't found.

    `settle` shortens the wait for the watch's fast look at devices that are offline: an
    entry the kernel had given up on is re-asked by broadcast at once, so a device back on
    the Wi-Fi answers within a second, while a sleeping one still needs the full wait."""
    lan = lan_of()
    if lan is None:
        return {
            "ok": False,
            "error": "no home network found: no default route over an Ethernet or Wi-Fi"
            " link with a private address",
        }
    targets = sweep_targets(lan, hints, sweep=sweep)
    send(targets)
    sleep(settle / 2)
    first = [n for n in table() if n.index == lan.index and n.state in PRESENT]
    answered = {n.ip for n in first}
    send([t for t in targets if t not in answered])
    sleep(settle - settle / 2)
    # A device confirmed at the first read counts even if its entry aged to STALE since:
    # the second nudge skips what already answered, so nothing makes the kernel re-probe
    # it, and an entry aging is not the device leaving.
    rows = [n for n in table() if n.index == lan.index] + first
    by_mac: dict[str, Neighbor] = {}
    for n in rows:
        # One MAC can sit on two addresses for a while after a new lease; the confirmed one
        # wins, else the first seen.
        if n.mac not in by_mac or (n.state in PRESENT and by_mac[n.mac].state not in PRESENT):
            by_mac[n.mac] = n
    devices = []
    for mac in macs:
        n = by_mac.get(mac)
        devices.append(
            {
                "mac": mac,
                "present": n is not None and n.state in PRESENT,
                "ip": n.ip if n is not None else None,
                "state": n.state if n is not None else "absent",
            }
        )
    return {
        "ok": True,
        "lan": {"iface": lan.iface, "address": lan.address, "prefix": lan.prefix},
        "nudged": len(targets),
        # Everyone else, as a number only.
        "others_present": sum(
            1 for n in by_mac.values() if n.state in PRESENT and n.mac not in macs
        ),
        "devices": devices,
    }


def private_mac(mac: str) -> bool:
    """The locally administered bit: set on the randomized ("private") Wi-Fi address a phone
    or tablet uses per network, clear on an address burned in at the factory."""
    try:
        return bool(int(mac[:2], 16) & 0x02)
    except ValueError:
        return False


def default_gateway(iface: str, route_table: str = "/proc/net/route") -> str | None:
    """The router's address: the default route's gateway on the LAN's interface."""
    try:
        with open(route_table) as f:
            rows = f.read().splitlines()[1:]
    except OSError:
        return None
    for row in rows:
        cols = row.split()
        if len(cols) < 8 or cols[0] != iface or cols[1] != "00000000":
            continue
        try:
            return socket.inet_ntoa(struct.pack("<I", int(cols[2], 16)))
        except (ValueError, struct.error):
            continue
    return None


def _clean_name(raw: object, ip: str) -> str | None:
    if not isinstance(raw, str):
        return None
    name = "".join(c for c in raw if c.isprintable()).strip().rstrip(".")[:NAME_MAX]
    return name if name and name != ip else None


def hostnames(
    ips: list[str],
    *,
    lookup: Callable[[str], tuple[str, list[str], list[str]]] = socket.gethostbyaddr,
    budget: float = NAME_BUDGET_S,
    pool: ThreadPoolExecutor | None = None,
) -> dict[str, str]:
    """Each address's name, where the host's resolver answers a reverse lookup within
    `budget` for all of them together. `gethostbyaddr` takes no timeout, so the lookups run
    on the long-lived pool and are left to finish on their own; an answer after the budget is
    dropped, and a lookup still queued then is canceled.

    The lookups go through the host's resolver, which on this house is the home DNS: the
    box keeps no list, but the reverse lookups themselves may show in AdGuard's query log."""
    if not ips:
        return {}
    pool = pool or _NAMES
    try:
        futures = {pool.submit(lookup, ip): ip for ip in ips}
    except RuntimeError:
        return {}
    done, pending = wait(futures, timeout=budget)
    for f in pending:
        f.cancel()
    out: dict[str, str] = {}
    for f in done:
        ip = futures[f]
        try:
            name = _clean_name(f.result()[0], ip)
        except (OSError, UnicodeError, IndexError):
            continue
        if name:
            out[ip] = name
    return out


def _ip_key(ip: str) -> int:
    return int(ipaddress.IPv4Address(ip))


def discover(
    *,
    lan_of: Callable[[], Lan | None] = find_lan,
    table: Callable[[], list[Neighbor]] = neighbors,
    send: Callable[[Iterable[str]], int] = nudge,
    sleep: Callable[[float], None] = time.sleep,
    names: Callable[[list[str]], dict[str, str]] = hostnames,
    gateway_of: Callable[[str], str | None] = default_gateway,
) -> dict[str, Any]:
    """Every device answering on the LAN now: its address, its MAC, whether that MAC is a
    private one, and its name when the resolver gives one.

    THE ONE ROUTE THAT NAMES OTHER DEVICES (see the module docstring): it runs only when the
    owner asks, to fill the "On the network now" picker; the box keeps no list of it (the
    reverse lookups may show in the home DNS's query log)."""
    lan = lan_of()
    if lan is None:
        return {
            "ok": False,
            "error": "no home network found: no default route over an Ethernet or Wi-Fi"
            " link with a private address",
        }
    targets = sweep_targets(lan, [])
    if not targets:
        return {"ok": False, "error": f"the home network is wider than {MAX_SWEEP} addresses"}
    send(targets)
    sleep(RENUDGE_S)
    first = [n for n in table() if n.index == lan.index and n.state in PRESENT]
    answered = {n.ip for n in first}
    send([t for t in targets if t not in answered])
    sleep(SETTLE_S - RENUDGE_S)
    by_ip: dict[str, Neighbor] = {n.ip: n for n in first}
    for n in table():
        if n.index == lan.index and n.state in PRESENT:
            by_ip.setdefault(n.ip, n)
    found = sorted(by_ip.values(), key=lambda n: _ip_key(n.ip))[:MAX_SWEEP]
    named = names([n.ip for n in found])
    return {
        "ok": True,
        "lan": {"iface": lan.iface, "address": lan.address, "prefix": lan.prefix},
        "gateway": gateway_of(lan.iface),
        "devices": [
            {
                "ip": n.ip,
                "mac": n.mac,
                "private": private_mac(n.mac),
                "hostname": named.get(n.ip),
            }
            for n in found
        ],
    }
