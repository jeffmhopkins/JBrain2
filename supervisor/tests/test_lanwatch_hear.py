"""The lanwatch sidecar's listener (deploy/lanwatch/hear.py) and its `/seen` long poll.

What is pinned: the kernel filter's exact bytes and what it passes, and that it is
locked; DHCP and ARP frames read from crafted bytes, only when they are the sender's
own; that only a registered MAC's sighting is ever kept (a registration lapses, and
there are at most MAX_WATCHED); that a poll answers as soon as a watched device is
heard and otherwise waits its timeout, with the listener's health; the listener's loop
(the LAN interface only, an address off the LAN dropped, an odd frame skipped) and the
server's side of their socketpair; that `/seen` is gated and validated like the other
routes and answers 503 while the listener isn't hearing; the fork, the privilege drop,
and the compose file's grant.
"""

from __future__ import annotations

import importlib.util
import itertools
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


def arp(src: str, op: int, spa: str, tpa: str, *, via: str | None = None) -> bytes:
    """An ARP frame from `src`, put on the wire by `via` (an AP's proxy ARP)."""
    body = struct.pack("!HHBBH", 1, 0x0800, 6, 4, op)
    body += _mac(src) + socket.inet_aton(spa) + b"\0" * 6 + socket.inet_aton(tpa)
    return _eth(via or src, 0x0806) + body


def dhcp(
    src: str,
    msg: int,
    requested: str | None = None,
    *,
    dport: int = 67,
    via: str | None = None,
    giaddr: str = "0.0.0.0",
) -> bytes:
    opts = bytes([53, 1, msg])
    if requested is not None:
        opts += bytes([50, 4]) + socket.inet_aton(requested)
    opts += b"\xff"
    bootp = bytes([1, 1, 6, 0]) + b"\0" * 20 + socket.inet_aton(giaddr)
    bootp += _mac(src) + b"\0" * 10 + b"\0" * 192
    bootp += hear.DHCP_MAGIC + opts
    udp = struct.pack("!HHHH", 68, dport, 8 + len(bootp), 0) + bootp
    ip = struct.pack(
        "!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0, b"\0" * 4, b"\xff" * 4
    )
    return _eth(via or src, 0x0800) + ip + udp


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


def test_a_proxied_arp_or_dhcp_frame_is_not_the_device() -> None:
    ap = "02:aa:00:00:00:09"
    # An access point answering ARP for its dozing client, from its own MAC.
    assert (
        hear.parse_frame(arp(PHONE, 2, "192.168.1.54", "192.168.1.1", via=ap)) is None
    )
    assert hear.parse_frame(dhcp(PHONE, 3, "192.168.1.54", via=ap)) is None
    # A relay agent's copy of a request carries the relay's MAC and its own address.
    relayed = dhcp(PHONE, 3, "192.168.1.54", via=ap, giaddr="192.168.1.2")
    assert hear.parse_frame(relayed) == hear.Heard(
        PHONE, "192.168.1.54", "dhcp-request"
    )


class FakeSock:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    def setsockopt(self, level: int, opt: int, value: Any) -> None:
        self.calls.append(("setsockopt", level, opt))

    def fileno(self) -> int:
        return 99

    def close(self) -> None:
        self.calls.append(("close",))


def test_the_filter_is_attached_and_locked_before_the_socket_is_bound() -> None:
    sock = FakeSock()
    ear = hear.open_ear(lambda: sock, lambda fd: sock.calls.append(("bind", fd)))
    assert ear is sock
    assert sock.calls == [
        ("setsockopt", socket.SOL_SOCKET, hear.SO_ATTACH_FILTER),
        ("setsockopt", socket.SOL_SOCKET, hear.SO_LOCK_FILTER),
        ("bind", 99),
    ]

    def refused(_fd: int) -> None:
        raise PermissionError("Operation not permitted")

    sock = FakeSock()
    with pytest.raises(PermissionError):
        hear.open_ear(lambda: sock, refused)
    assert sock.calls[-1] == ("close",)


def test_on_the_real_kernel_the_locked_filter_cant_be_changed() -> None:
    try:
        ear = hear.open_ear()
    except PermissionError:
        pytest.skip("no CAP_NET_RAW here")
    with ear:
        for opt, value in ((hear.SO_ATTACH_FILTER, b"\0" * 16), (27, 0)):
            with pytest.raises(PermissionError):
                ear.setsockopt(socket.SOL_SOCKET, opt, value)
        with pytest.raises(PermissionError):
            ear.setsockopt(socket.SOL_SOCKET, hear.SO_LOCK_FILTER, 0)


def test_past_max_watched_a_poll_is_a_429(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    s = hear.Sightings(clock)
    monkeypatch.setattr(hear, "MAX_WATCHED", 2)
    s.register([PHONE, OTHER], 0)
    with pytest.raises(hear.Crowded):
        s.register(["6a:00:00:00:00:03"], 0)
    # Renewing those already registered is fine, and a lapsed one frees its place
    # before the count, so the table never holds more than the cap.
    s.register([PHONE], 0)
    clock.t += hear.REGISTRATION_GRACE_S + 1
    s.register(["6a:00:00:00:00:03"], 0)
    assert set(s._watched) == {"6a:00:00:00:00:03"}
    monkeypatch.setattr(server, "_sightings", s)
    monkeypatch.setattr(server, "_deaf", None)
    code, raw = server.route(
        "POST", "/seen", b'{"macs": ["6a0000000001", "001122334455"], "timeout": 0}'
    )
    assert code == 429 and b"registered" in raw


def test_a_lapsed_registration_is_gone_when_heard() -> None:
    clock = Clock()
    s = hear.Sightings(clock)
    s.register([PHONE], 0)
    clock.t += hear.REGISTRATION_GRACE_S + 1
    assert s.heard(hear.Heard(PHONE, None, "arp-probe")) is False
    assert s._watched == {}


def test_each_answer_carries_the_listeners_health() -> None:
    clock = Clock()
    s = hear.Sightings(clock)
    assert s.wait([PHONE], 0, 0)["listener"] == {
        "frames_seen": 0,
        "last_frame_ago_s": None,
    }
    s.frames(41, 2.0)
    clock.t += 3
    assert s.wait([PHONE], 0, 0)["listener"] == {
        "frames_seen": 41,
        "last_frame_ago_s": 5.0,
    }


HOME = lan.Lan(iface="wlan0", index=3, address="192.168.1.10", prefix=24)


class Ear:
    """The listener's socket: frames to read, then a stop."""

    def __init__(self, frames: list[Any], stop: threading.Event) -> None:
        self.frames = frames
        self.stop = stop

    def recvfrom(self, _n: int) -> tuple[bytes, Any]:
        if not self.frames:
            self.stop.set()
            raise OSError("closed")
        f = self.frames.pop(0)
        if isinstance(f, Exception):
            raise f
        return f


def _listen(frames: list[Any], **kw: Any) -> list[dict[str, Any]]:
    import json

    sent: list[dict[str, Any]] = []
    stop = threading.Event()
    hear.listen(
        Ear(frames, stop),
        lambda raw: sent.append(json.loads(raw)),
        kw.pop("lan_of", lambda: HOME),
        stop,
        **kw,
    )
    return sent


def test_the_listener_sends_the_lans_sightings_and_skips_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = hear.parse_frame

    def parse(frame: bytes) -> Any:
        if frame == b"odd":
            raise ValueError("a frame the parser didn't expect")
        return real(frame)

    monkeypatch.setattr(hear, "parse_frame", parse)
    sent = _listen(
        [
            TimeoutError(),
            # The box's own frame, one on a docker bridge, one that won't parse.
            (
                arp(PHONE, 1, "192.168.1.54", "192.168.1.1"),
                ("wlan0", 0x0806, hear.PACKET_OUTGOING),
            ),
            (arp(OTHER, 1, "172.17.0.2", "172.17.0.1"), ("docker0", 0x0806, 1)),
            (b"odd", ("wlan0", 0x0806, 1)),
            (dhcp(PHONE, 3, "192.168.1.54"), ("wlan0", 0x0800, 1)),
            # Asking for the address it had on another network: the phone, no address.
            (dhcp(PHONE, 3, "10.9.0.4"), ("wlan0", 0x0800, 1)),
        ],
        clock=lambda: 0.0,
    )
    assert sent == [
        {"heard": [PHONE, "192.168.1.54", "dhcp-request"]},
        {"heard": [PHONE, None, "dhcp-request"]},
    ]


def test_the_listener_reports_looks_the_lan_up_again_and_ends_with_the_server() -> None:
    t = {"v": 0.0}
    looks: list[float] = []

    def lan_of() -> Any:
        looks.append(t["v"])
        if len(looks) == 2:
            raise OSError("netlink said no")
        return HOME

    def tick() -> float:
        t["v"] += 31.0
        return t["v"]

    frame = (arp(PHONE, 1, "192.168.1.54", "192.168.1.1"), ("wlan0", 0x0806, 1))
    sent = _listen([frame, frame, frame, frame], lan_of=lan_of, clock=tick)
    # Looked up at the start and again each LAN_LOOK_S; the look that failed hears
    # nothing until the next one (the first two frames).
    assert len(looks) >= 3
    assert all(b - a >= hear.LAN_LOOK_S for a, b in itertools.pairwise(looks[1:]))
    reports = [m for m in sent if "frames" in m]
    assert reports[0] == {"frames": 0, "ago_s": None}
    assert reports[-1]["frames"] == 2
    assert sum("heard" in m for m in sent) == 2
    # The server gone: the loop ends without reading.
    assert _listen([frame], alive=lambda: False) == []


def test_a_send_failing_ends_the_listener() -> None:
    def gone(_raw: bytes) -> None:
        raise BrokenPipeError

    frame = (arp(PHONE, 1, "192.168.1.54", "192.168.1.1"), ("wlan0", 0x0806, 1))
    with pytest.raises(BrokenPipeError):
        hear.listen(
            Ear([frame], threading.Event()), gone, lambda: HOME, clock=lambda: 0.0
        )


class Conn:
    def __init__(self, *messages: bytes | Exception) -> None:
        self.messages = list(messages)
        self.closed = False

    def recv(self, n: int) -> bytes:
        assert n == hear.MESSAGE_MAX
        if not self.messages:
            return b""
        m = self.messages.pop(0)
        if isinstance(m, Exception):
            raise m
        return m

    def close(self) -> None:
        self.closed = True


def test_the_server_checks_what_the_listener_sends() -> None:
    s = hear.Sightings()
    s.register([PHONE, OTHER], 25)
    hear.receive(
        Conn(
            b"not json",
            b"[1]",
            b'{"heard": ["::::::::::::::::a", null, "arp-probe"]}',
            b'{"heard": ["6A:00:00:00:00:01", null, "arp-probe"]}',
            b'{"heard": ["00:11:22:33:44:55", null, "a-kind-it-never-sends"]}',
            b'{"heard": ["00:11:22:33:44:55", "999.1.1.1", "arp-probe"]}',
            b'{"frames": -1}',
            b'{"frames": 7, "ago_s": 1e300}',
            InterruptedError(),
            b'{"heard": ["6a:00:00:00:00:01", "192.168.1.54", "dhcp-request"]}',
            b'{"frames": 7, "ago_s": 1.5}',
        ),
        s,
    )
    out = s.wait([PHONE, OTHER], 0, 0)
    assert [(x["mac"], x["ip"]) for x in out["sightings"]] == [(PHONE, "192.168.1.54")]
    assert out["listener"]["frames_seen"] == 7


def test_the_listener_ending_makes_seen_a_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_deaf", None)
    reaped: list[int] = []
    conn = Conn(b'{"frames": 1, "ago_s": 0}')
    server.hear_from(conn, 42, lambda pid, _f: reaped.append(pid))
    assert conn.closed and reaped == [42]
    code, raw = server.route(
        "POST", "/seen", b'{"macs": ["6a0000000001"], "timeout": 0}'
    )
    assert code == 503 and b"listener stopped" in raw
    monkeypatch.setattr(server, "_deaf", None)
    server.hear_from(Conn(OSError("reset")), None)
    assert "reset" in (server._deaf or "")


def test_the_listener_is_forked_and_the_server_keeps_no_packet_socket() -> None:
    class Sock:
        closed = False

        def close(self) -> None:
            self.closed = True

    ear = Sock()
    conn, pid = server.spawn_listener(ear, fork=lambda: 4321)
    with conn:
        assert pid == 4321 and ear.closed


class Exited(BaseException):
    pass


def _exit(code: int) -> None:
    raise Exited(code)


def test_the_forked_childs_branch_can_never_be_left() -> None:
    class Sock:
        closed = False

        def close(self) -> None:
            self.closed = True

    ran: list[Any] = []
    ear = Sock()
    # A child that returns still exits, before the server's code could run.
    with pytest.raises(Exited) as out:
        server.spawn_listener(
            ear,
            fork=lambda: 0,
            child=lambda e, c, parent: ran.append((e, c, parent)),
            exit_=_exit,
        )
    assert out.value.args == (1,) and not ear.closed
    ((got_ear, listener_end, parent),) = ran
    assert got_ear is ear and parent == server.os.getpid()
    listener_end.close()

    # And one that raises.
    def broken(_e: Any, c: Any, _p: int) -> None:
        c.close()
        raise RuntimeError("the listener fell over")

    with pytest.raises(Exited):
        server.spawn_listener(Sock(), fork=lambda: 0, child=broken, exit_=_exit)


def test_a_listener_that_cant_be_started_is_deaf_with_its_socket_closed() -> None:
    class Sock:
        closed = False

        def close(self) -> None:
            self.closed = True

    def no_fork(_ear: Any) -> tuple[Any, int]:
        raise OSError("Resource temporarily unavailable")

    ear = Sock()
    conn, pid, why = server.start_listener(ear, None, no_fork)
    assert (conn, pid) == (None, None) and ear.closed
    assert "Resource temporarily unavailable" in (why or "")
    assert server.start_listener(None, "no CAP_NET_RAW") == (
        None,
        None,
        "no CAP_NET_RAW",
    )
    assert server.start_listener(ear, None, lambda _e: ("conn", 7)) == ("conn", 7, None)


def test_healthz_says_whether_the_listener_hears_and_stays_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    monkeypatch.setattr(server, "_deaf", "the listener stopped")
    code, raw = server.gate("GET", "/healthz", "1.2.3.4", False, "")
    assert code == 200 and json.loads(raw) == {"ok": True, "listener": "deaf"}
    # Nothing of why: the probe is answered before the gate checks who asks.
    assert b"stopped" not in raw
    monkeypatch.setattr(server, "_deaf", None)
    assert json.loads(server.healthz()[1])["listener"] == "hearing"


def test_start_ear_says_why_it_cant_hear() -> None:
    def no_cap() -> Any:
        raise PermissionError("Operation not permitted")

    def no_netlink() -> Any:
        raise OSError("netlink said no")

    assert server.start_ear(lambda: None, no_cap)[1] is not None
    ear, why = server.start_ear(no_netlink, no_cap)
    assert ear is None and "netlink said no" in (why or "")
    ear, why = server.start_ear(lambda: HOME, no_cap)
    assert ear is None and "CAP_NET_RAW" in (why or "")
    assert server.start_ear(lambda: HOME, lambda: "ear") == ("ear", None)


CLEAN = "Name:\tpython\nCapPrm:\t0000000000000000\nCapEff:\t0000000000000000\n"
CLEAN += "CapBnd:\t00000000000020c0\nCapAmb:\t0000000000000000\n"


class Ids:
    """os's uid and gid calls, as root dropping to another uid sees them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[Any] = []
        self.uid = self.gid = 0
        self.groups: list[int] = [0]
        self.saved_uid: int | None = None
        m = monkeypatch
        m.setattr(server.os, "geteuid", lambda: self.uid)
        m.setattr(server.os, "setgroups", self.setgroups)
        m.setattr(server.os, "setgid", self.setgid)
        m.setattr(server.os, "setuid", self.setuid)
        m.setattr(server.os, "getgroups", lambda: list(self.groups))
        m.setattr(
            server.os,
            "getresuid",
            lambda: (self.uid, self.uid, self.uid if self.saved_uid is None else 0),
        )
        m.setattr(server.os, "getresgid", lambda: (self.gid,) * 3)

    def setgroups(self, g: list[int]) -> None:
        self.calls.append(("groups", g))
        self.groups = list(g)

    def setgid(self, g: int) -> None:
        self.calls.append(("gid", g))
        self.gid = g

    def setuid(self, u: int) -> None:
        self.calls.append(("uid", u))
        self.uid = u


def test_dropping_root_clears_every_capability(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ids = Ids(monkeypatch)
    status = tmp_path / "status"
    status.write_text(CLEAN)
    server.drop_privileges(status_path=str(status))
    assert ids.calls == [("groups", []), ("gid", 1000), ("uid", 1000)]
    # Already unprivileged: nothing to do.
    ids.calls.clear()
    server.drop_privileges(status_path=str(status))
    assert ids.calls == []
    # The listener's own uid.
    ids.uid = 0
    server.drop_privileges(server.LISTEN_AS_UID, status_path=str(status))
    assert ids.calls[-1] == ("uid", server.LISTEN_AS_UID)


@pytest.mark.parametrize(
    "left",
    [
        "CapEff:\t0000000000002000\n",
        "CapPrm:\t0000000000002000\n",
        "CapAmb:\t0000000000002000\n",
        "no such field\n",
        "saved uid",
    ],
)
def test_anything_left_after_the_drop_refuses_to_go_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, left: str
) -> None:
    ids = Ids(monkeypatch)
    status = tmp_path / "status"
    if left == "saved uid":
        ids.saved_uid = 0
        status.write_text(CLEAN)
    elif left.startswith("no such"):
        status.write_text(left)
    else:
        name = left.split(":")[0]
        status.write_text(
            "".join(r + "\n" for r in CLEAN.splitlines() if not r.startswith(name))
            + left
        )
    with pytest.raises(SystemExit):
        server.drop_privileges(status_path=str(status))


def test_root_without_setuid_refuses_to_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server.os, "geteuid", lambda: 0)

    def refused(_g: Any) -> None:
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(server.os, "setgroups", refused)
    with pytest.raises(SystemExit):
        server.drop_privileges()


def test_even_unprivileged_it_checks_before_going_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ids = Ids(monkeypatch)
    ids.uid = ids.gid = 1000
    status = tmp_path / "status"
    status.write_text(CLEAN)
    server.drop_privileges(status_path=str(status))
    # The listener must not be the server's uid.
    with pytest.raises(SystemExit):
        server.drop_privileges(
            server.LISTEN_AS_UID, status_path=str(status), forbid=server.RUN_AS_UID
        )
    ids.uid = ids.gid = server.LISTEN_AS_UID
    server.drop_privileges(
        server.LISTEN_AS_UID, status_path=str(status), forbid=server.RUN_AS_UID
    )
    # A capability held, or a saved id of 0, without being root: refused all the same.
    status.write_text(CLEAN.replace("CapPrm:\t0000000000000000", "CapPrm:\t2000"))
    with pytest.raises(SystemExit):
        server.drop_privileges(status_path=str(status))
    status.write_text(CLEAN)
    ids.saved_uid = 0
    with pytest.raises(SystemExit):
        server.drop_privileges(status_path=str(status))
    ids.saved_uid = None
    monkeypatch.setattr(server.os, "getresgid", lambda: (1001, 0, 1001))
    with pytest.raises(SystemExit):
        server.drop_privileges(status_path=str(status))


def test_compose_grants_the_listener_exactly_what_it_drops() -> None:
    import yaml

    spec = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())["services"][
        "lanwatch"
    ]
    assert spec["cap_drop"] == ["ALL"]
    assert set(spec["cap_add"]) == {"NET_RAW", "SETUID", "SETGID"}
    assert len(spec["cap_add"]) == 3
    assert "no-new-privileges:true" in spec["security_opt"]
    assert spec["read_only"] is True
    assert spec["security_opt"] == ["no-new-privileges:true"]
    for key in ("privileged", "pid", "ipc", "devices", "userns_mode"):
        assert key not in spec, key
    assert spec["volumes"] == ["lanwatch_secrets:/run/jbrain-lanwatch:ro"]
    # It starts as root to hold NET_RAW at all, and drops itself (drop_privileges).
    assert "user" not in spec
    dockerfile = (DEPLOY / "Dockerfile.lanwatch").read_text()
    assert not any(
        row.strip().upper().startswith("USER ") for row in dockerfile.splitlines()
    )
