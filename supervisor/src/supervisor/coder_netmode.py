"""Per-session network modes in coder-egress (CODER_SESSIONS_PLAN C2b).

Each gateway dials coder-egress from its fixed coder_core address, so the address is
the session: `coder-acl set modes` takes one `<ip> <mode> [hosts]` line per gateway and
puts each in its mode's list (Off, Code with its hosts, Web, or the smoke's), all
inside the existing gate. A gateway in no list is refused.

The lines are rebuilt whole on every push, from the gateways docker has on coder_core
now (plus one about to start) and the modes the api last pushed for its session rows.
An address is never remembered: `pick_core_ip` reuses the lowest free one, so a line
left by a failed stop must never reach the next session to take it. A session gateway
with no mode pushed yet, and any address two gateways claim, render as nothing
reachable.

The hosts reach Squid config, so they are matched whole here (and again by coder-acl)
and reduced to a set Squid accepts: Squid 6 refuses a dstdomain list that names a host
and also a suffix covering it.
"""

from __future__ import annotations

import contextlib
import ipaddress
import re
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from supervisor.coder_host import (
    CODER_CORE_GW_RANGE,
    CODER_SESSION_KIND,
    CODER_SMOKE_KIND,
    EGRESS_WRITE_ARGV,
    valid_sid,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from supervisor.coder_docker import ExecResult

MODES = ("off", "code", "web")
SMOKE_MODE = "smoke"
# A host name or a leading-dot suffix: at least two lowercase labels, the last
# alphabetic, so never an address and never a wildcard. coder-acl matches the same.
HOST_RE = re.compile(r"\.?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
MAX_HOST_CHARS = 253
# A Code session's list: the owner's Setting (at most 64), its own (at most 16) and
# its repo's host. coder-acl's line cap holds the longest line this allows (a test
# reads it from the script).
MAX_HOSTS = 96
# Rows the api may name: every session not stopped, far above the live cap.
MAX_ENTRIES = 64
EGRESS_MODES_ARGV = (*EGRESS_WRITE_ARGV, "modes")
EXEC_TIMEOUT_S = 15.0


class ModesError(RuntimeError):
    """coder-egress could not be reached or would not take the lists."""


@dataclass(frozen=True, slots=True)
class ModeEntry:
    mode: str
    hosts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CoreGateway:
    sid: str
    kind: str
    ip: str


class ModesDocker(Protocol):
    def core_gateways(self) -> list[CoreGateway]: ...

    def egress_exec(
        self, argv: Sequence[str], stdin: bytes | None, timeout_s: float, cap: int = ...
    ) -> ExecResult: ...


def valid_host(host: object) -> bool:
    return (
        isinstance(host, str)
        and len(host) <= MAX_HOST_CHARS
        and HOST_RE.fullmatch(host) is not None
    )


def canonical_hosts(hosts: Iterable[str]) -> tuple[str, ...]:
    """The hosts, each checked whole, without repeats and without any a listed suffix
    already covers (`.github.com` covers `github.com` and `api.github.com`), sorted.
    ValueError on any host that is not a plain name or suffix."""
    unique: set[str] = set()
    for host in hosts:
        if not valid_host(host):
            raise ValueError("a host is not a plain name or a leading-dot suffix")
        unique.add(host)
    suffixes = {h for h in unique if h.startswith(".")}

    def covered(host: str) -> bool:
        return any(s != host and (host == s[1:] or host.endswith(s)) for s in suffixes)

    out = tuple(sorted(h for h in unique if not covered(h)))
    if len(out) > MAX_HOSTS:
        raise ValueError(f"more than {MAX_HOSTS} hosts")
    return out


def parse_entry(mode: str, hosts: Sequence[str]) -> ModeEntry:
    """A session's mode as the api sent it; hosts only mean something in Code."""
    if mode not in MODES:
        raise ValueError("unknown network mode")
    if mode != "code":
        return ModeEntry(mode)
    return ModeEntry(mode, canonical_hosts(hosts))


def _gateway_ip(raw: str) -> str | None:
    try:
        ip = ipaddress.IPv4Address(raw)
    except ValueError:
        return None
    if str(ip) != raw or ip not in CODER_CORE_GW_RANGE:
        return None
    return raw


def _line(gateway: CoreGateway, table: Mapping[str, ModeEntry]) -> str:
    if gateway.kind == CODER_SMOKE_KIND:
        return f"{gateway.ip} {SMOKE_MODE}"
    entry = table.get(gateway.sid) if gateway.kind == CODER_SESSION_KIND else None
    if (
        entry is None
        or entry.mode == "off"
        or (entry.mode == "code" and not entry.hosts)
    ):
        return f"{gateway.ip} off"
    if entry.mode == "web":
        return f"{gateway.ip} web"
    return f"{gateway.ip} code " + " ".join(entry.hosts)


def render(gateways: Iterable[CoreGateway], table: Mapping[str, ModeEntry]) -> bytes:
    """`coder-acl set modes`'s input: one line per gateway address, sorted."""
    by_ip: dict[str, set[CoreGateway]] = {}
    for gateway in gateways:
        ip = _gateway_ip(gateway.ip)
        if ip is not None and valid_sid(gateway.sid):
            by_ip.setdefault(ip, set()).add(gateway)
    lines: list[str] = []
    for ip in sorted(by_ip, key=ipaddress.IPv4Address):
        claims = by_ip[ip]
        # Two gateways on one address cannot be told apart by Squid: neither is listed.
        if len(claims) != 1:
            continue
        lines.append(_line(next(iter(claims)), table))
    return "".join(f"{line}\n" for line in lines).encode()


class EgressModes:
    """The modes the api last pushed, and the pushes into coder-egress. Shared by the
    smoke and the session lifecycle, so every gateway start pushes from one table."""

    def __init__(self, docker: ModesDocker) -> None:
        self._docker = docker
        self._lock = threading.Lock()
        self._table: dict[str, ModeEntry] = {}
        self._pending: dict[str, CoreGateway] = {}

    def set_table(self, entries: Mapping[str, ModeEntry]) -> int:
        """Replace the table (the api's rows, whole) and push; how many gateways the
        pushed lines name. The table is kept only once coder-egress took it: a refused
        one must not reach the next gateway start's push."""
        if len(entries) > MAX_ENTRIES:
            raise ValueError(f"more than {MAX_ENTRIES} sessions")
        if not all(valid_sid(sid) for sid in entries):
            raise ValueError("bad sid")
        table = dict(entries)
        with self._lock:
            listed = self._push_locked(table)
            self._table = table
            return listed

    def push(self) -> int:
        with self._lock:
            return self._push_locked(self._table)

    def _push_locked(self, table: Mapping[str, ModeEntry]) -> int:
        try:
            gateways = [*self._docker.core_gateways(), *self._pending.values()]
            body = render(gateways, table)
            result = self._docker.egress_exec(EGRESS_MODES_ARGV, body, EXEC_TIMEOUT_S)
        except Exception as exc:
            raise ModesError(
                f"coder-egress modes failed ({type(exc).__name__}: {str(exc)[:200]})"
            ) from None
        if result.exit_code != 0:
            raise ModesError(
                f"coder-egress refused the modes (exit {result.exit_code})"
            )
        return body.count(b"\n")

    @contextlib.contextmanager
    def starting(self, sid: str, kind: str, ip: str) -> Iterator[None]:
        """Push with a gateway about to start at `ip` listed, before it can dial out;
        it stays listed while it starts, after which docker lists it."""
        if not valid_sid(sid) or _gateway_ip(ip) is None:
            raise ValueError("bad gateway")
        with self._lock:
            self._pending[sid] = CoreGateway(sid, kind, ip)
            try:
                self._push_locked(self._table)
            except ModesError:
                self._pending.pop(sid, None)
                raise
        try:
            yield
        finally:
            with self._lock:
                self._pending.pop(sid, None)
