"""The lanwatch sidecar's listener (deploy/lanwatch/hear.py) and its `/seen` long poll.

What is pinned: the kernel filter's exact bytes and what it passes, DHCP and ARP
frames read from crafted bytes, that only a registered MAC's sighting is ever kept
(and a registration lapses), that a poll answers as soon as a watched device is heard
and otherwise waits its timeout, that `/seen` is gated and validated like the other
routes and answers 503 while the listener isn't hearing, and the start-up's privilege
drop.
"""

from __future__ import annotations

import importlib.util
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _load(name: str, filename: str):
    folder = str(DEPLOY / "lanwatch")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, DEPLOY / f"lanwatch/{filename}")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lan = _load("lan", "lan.py")
hear = _load("hear", "hear.py")
server = _load("lanwatch_server", "server.py")

PHONE = "6a:00:00:00:00:01"
OTHER = "00:11:22:33:44:55"
BCAST = b"\xff" * 6


def _mac(m: str) -> bytes:
    return bytes(int(x, 16) for x in m.split(":"))


def _eth(src: str, kind: int) -> bytes:
    return BCAST + _mac(src) + struct.pack("!H", kind)


def arp(src: str, op: int, spa: str, tpa: str) -> bytes:
    body = struct.pack("!HHBBH", 1, 0x0800, 6, 4, op)
    body += _mac(src) + socket.inet_aton(spa) + b"\0" * 6 + socket.inet_aton(tpa)
    return _eth(src, 0x0806) + body


def dhcp(src: str, msg: int, requested: str | None = None, *, dport: int = 67) -> bytes:
    opts = bytes([53, 1, msg])
    if requested is not None:
        opts += bytes([50, 4]) + socket.inet_aton(requested)
    opts += b"\xff"
    bootp = bytes([1, 1, 6, 0]) + b"\0" * 24 + _mac(src) + b"\0" * 10 + b"\0" * 192
    bootp += hear.DHCP_MAGIC + opts
    udp = struct.pack("!HHHH", 68, dport, 8 + len(bootp), 0) + bootp
    ip = struct.pack(
        "!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0, b"\0" * 4, b"\xff" * 4
    )
    return _eth(src, 0x0800) + ip + udp


def run_bpf(frame: bytes) -> int:
    """A tiny interpreter for the opcodes the filter uses, so its bytes are tested
    against frames, not against themselves."""
    a = x = 0
    pc = 0
    prog = hear.BPF_PROGRAM
    while True:
        code, jt, jf, k = prog[pc]
        pc += 1
        if code == 0x28:
            a = struct.unpack("!H", frame[k : k + 2])[0]
        elif code == 0x30:
            a = frame[k]
        elif code == 0xB1:
            x = 4 * (frame[k] & 0x0F)
        elif code == 0x48:
            a = struct.unpack("!H", frame[x + k : x + k + 2])[0]
        elif code == 0x15:
            pc += jt if a == k else jf
        elif code == 0x45:
            pc += jt if a & k else jf
        elif code == 0x06:
            return k
        else:
            raise AssertionError(f"unknown opcode {code:#x}")


def test_the_filter_bytes_are_the_kernels_sock_filter_array() -> None:
    raw = hear.bpf_bytes()
    assert len(raw) == 8 * len(hear.BPF_PROGRAM) == 96
    assert raw[:8] == b"\x28\x00\x00\x00\x0c\x00\x00\x00"
    assert raw[8:16] == b"\x15\x00\x08\x00\x06\x08\x00\x00"
    assert raw[-8:] == b"\x06\x00\x00\x00\x00\x00\x00\x00"


def test_the_filter_passes_arp_and_dhcp_requests_and_nothing_else() -> None:
    assert run_bpf(arp(PHONE, 1, "192.168.1.54", "192.168.1.1")) > 0
    assert run_bpf(dhcp(PHONE, 3, "192.168.1.54")) > 0
    # A server's DHCP reply, a DNS query, a TCP segment and IPv6 never reach it.
    assert run_bpf(dhcp(PHONE, 5, dport=68)) == 0
    dns = bytearray(dhcp(PHONE, 1))
    dns[36:38] = struct.pack("!H", 53)
    assert run_bpf(bytes(dns)) == 0
    tcp = bytearray(dhcp(PHONE, 1))
    tcp[23] = 6
    assert run_bpf(bytes(tcp)) == 0
    assert run_bpf(_eth(PHONE, 0x86DD) + b"\0" * 60) == 0
    frag = bytearray(dhcp(PHONE, 1))
    frag[20:22] = struct.pack("!H", 0x0001)
    assert run_bpf(bytes(frag)) == 0


def test_reads_dhcp_requests() -> None:
    assert hear.parse_frame(dhcp(PHONE, 1)) == hear.Heard(PHONE, None, "dhcp-discover")
    assert hear.parse_frame(dhcp(PHONE, 3, "192.168.1.54")) == hear.Heard(
        PHONE, "192.168.1.54", "dhcp-request"
    )
    assert hear.parse_frame(dhcp(PHONE, 5, dport=68)) is None
    assert hear.parse_frame(dhcp(PHONE, 3)[:200]) is None


def test_reads_arp_from_its_sender() -> None:
    assert hear.parse_frame(arp(PHONE, 1, "0.0.0.0", "192.168.1.54")) == hear.Heard(
        PHONE, None, "arp-probe"
    )
    assert hear.parse_frame(
        arp(PHONE, 1, "192.168.1.54", "192.168.1.54")
    ) == hear.Heard(PHONE, "192.168.1.54", "arp-announce")
    assert hear.parse_frame(arp(PHONE, 1, "192.168.1.54", "192.168.1.1")) == hear.Heard(
        PHONE, "192.168.1.54", "arp-request"
    )
    assert hear.parse_frame(arp(PHONE, 1, "192.168.1.54", "192.168.1.1")[:30]) is None
    assert hear.parse_frame(b"short") is None


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_only_a_registered_mac_is_kept_and_a_registration_lapses() -> None:
    clock = Clock()
    s = hear.Sightings(clock)
    assert s.heard(hear.Heard(PHONE, "192.168.1.54", "arp-request")) is False
    s.register([PHONE], 25)
    assert s.heard(hear.Heard(OTHER, "192.168.1.30", "arp-request")) is False
    assert s.heard(hear.Heard(PHONE, "192.168.1.54", "arp-request")) is True
    assert OTHER not in repr(s._latest) and OTHER not in repr(s._watched)
    out = s.wait([PHONE], 0, 0)
    assert [x["mac"] for x in out["sightings"]] == [PHONE]
    # A watch that stops polling stops being remembered.
    clock.t += 25 + hear.REGISTRATION_GRACE_S + 1
    s.register([], 0)
    assert s.heard(hear.Heard(PHONE, "192.168.1.54", "arp-request")) is False
    assert PHONE not in repr(s._latest)


def test_a_poll_answers_as_soon_as_a_watched_device_is_heard() -> None:
    s = hear.Sightings()
    s.register([PHONE], 25)
    threading.Timer(
        0.1, lambda: s.heard(hear.Heard(PHONE, None, "dhcp-discover"))
    ).start()
    started = time.monotonic()
    out = s.wait([PHONE], 0, 5)
    assert time.monotonic() - started < 2
    assert out["sightings"][0]["kind"] == "dhcp-discover"
    # The cursor moves past it: the next poll waits for a new one, its timeout out.
    started = time.monotonic()
    again = s.wait([PHONE], out["cursor"], 0.2)
    assert again["sightings"] == [] and time.monotonic() - started >= 0.2
    # A cursor from before a restart starts over.
    assert s.wait([PHONE], 999, 0)["sightings"][0]["mac"] == PHONE


def test_the_read_loop_skips_the_boxs_own_frames_and_strangers() -> None:
    frames = [
        (arp(OTHER, 1, "192.168.1.30", "192.168.1.1"), ("wlan0", 0x0806, 1)),
        (
            arp(PHONE, 1, "192.168.1.54", "192.168.1.1"),
            ("wlan0", 0x0806, hear.PACKET_OUTGOING),
        ),
        (dhcp(PHONE, 3, "192.168.1.54"), ("wlan0", 0x0800, 1)),
    ]
    stop = threading.Event()

    class Ear:
        def recvfrom(self, _n: int) -> tuple[bytes, Any]:
            if not frames:
                stop.set()
                raise OSError("closed")
            return frames.pop(0)

    s = hear.Sightings()
    s.register([PHONE], 25)
    hear.listen(Ear(), s, stop)
    out = s.wait([PHONE, OTHER], 0, 0)
    assert [(x["mac"], x["kind"]) for x in out["sightings"]] == [
        (PHONE, "dhcp-request")
    ]


def _route(body: bytes, seen: Any) -> tuple[int, bytes]:
    return server.route("POST", "/seen", body, seen=seen)


def test_seen_is_validated_and_never_takes_the_check_lock() -> None:
    asked: list[Any] = []

    def seen(macs: list[str], since: int, timeout: float) -> dict[str, Any]:
        asked.append((macs, since, timeout))
        return {"ok": True, "cursor": 0, "sightings": []}

    for bad in (
        b'{"macs": []}',
        b'{"macs": ["nope"]}',
        b'{"macs": ["6a0000000001"], "since": -1}',
        b'{"macs": ["6a0000000001"], "since": true}',
        b'{"macs": ["6a0000000001"], "timeout": "5"}',
    ):
        assert _route(bad, seen)[0] == 400, bad
    assert server._checking.acquire(blocking=False)
    try:
        code, _ = _route(
            b'{"macs": ["6A-00-00-00-00-01"], "since": 3, "timeout": 90}', seen
        )
    finally:
        server._checking.release()
    assert code == 200
    assert asked == [([PHONE], 3, 25.0)]


def test_seen_is_a_503_while_the_listener_isnt_hearing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server, "_deaf", "no CAP_NET_RAW")
    code, raw = server.route(
        "POST", "/seen", b'{"macs": ["6a0000000001"], "timeout": 0}'
    )
    assert code == 503 and b"no CAP_NET_RAW" in raw
    monkeypatch.setattr(server, "_deaf", None)
    assert (
        server.route("POST", "/seen", b'{"macs": ["6a0000000001"], "timeout": 0}')[0]
        == 200
    )


def test_seen_holds_only_a_few_polls_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_polls", threading.BoundedSemaphore(1))
    assert server._polls.acquire(blocking=False)
    try:
        code, _ = _route(b'{"macs": ["6a0000000001"]}', lambda *_a: {"ok": True})
    finally:
        server._polls.release()
    assert code == 429


def test_seen_is_gated_like_presence() -> None:
    tok = lambda: b"secret"  # noqa: E731
    assert (
        server.gate("POST", "/seen", "1.2.3.4", False, "Bearer secret", tok)[0] == 403
    )
    assert (
        server.gate("POST", "/seen", "172.17.0.2", True, "Bearer nope", tok)[0] == 401
    )
    assert (
        server.gate("POST", "/seen", "172.17.0.2", True, "Bearer secret", tok) is None
    )


def test_start_ear_says_why_it_cant_hear() -> None:
    home = lan.Lan(iface="wlan0", index=3, address="192.168.1.10", prefix=24)

    def no_cap(_iface: str) -> Any:
        raise PermissionError("Operation not permitted")

    assert server.start_ear(lambda: None, no_cap)[1] is not None
    ear, why = server.start_ear(lambda: home, no_cap)
    assert ear is None and "CAP_NET_RAW" in (why or "")
    assert server.start_ear(lambda: home, lambda iface: iface) == ("wlan0", None)


def test_dropping_root_clears_every_capability(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[Any] = []
    euid = {"v": 0}
    monkeypatch.setattr(server.os, "geteuid", lambda: euid["v"])
    monkeypatch.setattr(server.os, "setgroups", lambda g: calls.append(("groups", g)))
    monkeypatch.setattr(server.os, "setgid", lambda g: calls.append(("gid", g)))

    def setuid(u: int) -> None:
        calls.append(("uid", u))
        euid["v"] = u

    monkeypatch.setattr(server.os, "setuid", setuid)
    status = tmp_path / "status"
    status.write_text("Name:\tpython\nCapEff:\t0000000000000000\n")
    server.drop_privileges(status_path=str(status))
    assert calls == [("groups", []), ("gid", 1000), ("uid", 1000)]
    # Already unprivileged: nothing to do.
    calls.clear()
    server.drop_privileges(status_path=str(status))
    assert calls == []
    # A capability left after the drop: refuse to serve.
    euid["v"] = 0
    status.write_text("CapEff:\t0000000000002000\n")
    with pytest.raises(SystemExit):
        server.drop_privileges(status_path=str(status))


def test_root_without_setuid_refuses_to_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server.os, "geteuid", lambda: 0)

    def refused(_g: Any) -> None:
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(server.os, "setgroups", refused)
    with pytest.raises(SystemExit):
        server.drop_privileges()
