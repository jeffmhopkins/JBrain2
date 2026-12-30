"""The `deploy/lanwatch` sidecar, loaded by path like `jcontrol`.

What is pinned: only the MACs asked about leave it (everyone else is a count), only a
confirmed answer counts as present, the nudge never leaves the LAN's own subnet, the
netlink parsing against packets built the kernel's way and against the real kernel, and
every control route fails closed without a token or from off the docker bridge.
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import socket
import struct
import sys
from pathlib import Path
from typing import Any

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _load(name: str, filename: str):
    folder = str(DEPLOY / "lanwatch")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location(name, DEPLOY / f"lanwatch/{filename}")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Bare name: server.py imports `lan`; this must be the same module.
lan = _load("lan", "lan.py")
server = _load("lanwatch_server", "server.py")

LAN = lan.Lan(iface="wlan0", index=3, address="192.168.1.10", prefix=24)
MINE = "6a:00:00:00:00:01"


def _rta(kind: int, value: bytes) -> bytes:
    raw = struct.pack("=HH", 4 + len(value), kind) + value
    return raw + b"\0" * (-len(raw) % 4)


def _msg(kind: int, payload: bytes) -> bytes:
    raw = struct.pack("=IHHII", 16 + len(payload), kind, 2, 1, 0) + payload
    return raw + b"\0" * (-len(raw) % 4)


def _neigh(
    ip: str, mac: str, state: int, index: int = 3, family: int = socket.AF_INET
) -> bytes:
    head = struct.pack("=BBHiHBB", family, 0, 0, index, state, 0, 1)
    ll = bytes(int(b, 16) for b in mac.split(":"))
    return head + _rta(lan.NDA_DST, socket.inet_aton(ip)) + _rta(lan.NDA_LLADDR, ll)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("6A-8A-0A-4F-A0-F0", "6a:8a:0a:4f:a0:f0"),
        ("6a8a0a4fa0f0", "6a:8a:0a:4f:a0:f0"),
        ("6a:8a:0a:4f:a0:f0", "6a:8a:0a:4f:a0:f0"),
        ("6a:8a:0a:4f:a0", None),
        ("zz:8a:0a:4f:a0:f0", None),
        ("6a:8a:0a:4f:a0:f0:11", None),
        (12, None),
    ],
)
def test_normal_mac(raw: Any, want: str | None) -> None:
    assert lan.normal_mac(raw) == want


def test_find_lan_refuses_a_link_that_is_not_the_house(tmp_path: Path) -> None:
    # A VPN's default route (tun/wg are not Ethernet-type) is never swept.
    assert lan.find_lan("lo", kind=lambda _n: 65534) is None
    assert lan.find_lan("nosuchif0", kind=lambda _n: 1) is None
    # Loopback has an address, but not a private non-loopback one.
    assert lan.find_lan("lo", kind=lambda _n: 1) is None
    (tmp_path / "eth9").mkdir()
    (tmp_path / "eth9" / "type").write_text("1\n")
    assert lan.link_type("eth9", str(tmp_path)) == 1
    assert lan.link_type("none", str(tmp_path)) is None


def test_parses_a_neighbor_dump_the_kernel_way() -> None:
    raw = (
        _msg(lan.RTM_NEWNEIGH, _neigh("192.168.1.54", MINE, 0x02))
        + _msg(lan.RTM_NEWNEIGH, _neigh("192.168.1.9", "00:11:22:33:44:55", 0x20))
        + _msg(lan.RTM_NEWNEIGH, b"\x02short")
        + _msg(lan.NLMSG_DONE, b"\0\0\0\0")
    )
    payloads, done = lan.parse_dump(raw, lan.RTM_NEWNEIGH)
    assert done
    rows = [n for p in payloads if (n := lan.parse_neighbor(p))]
    assert rows == [
        lan.Neighbor(ip="192.168.1.54", mac=MINE, state="reachable", index=3),
        lan.Neighbor(
            ip="192.168.1.9", mac="00:11:22:33:44:55", state="failed", index=3
        ),
    ]
    # An IPv6 neighbor, or one with no hardware address yet, is not a device to report.
    assert (
        lan.parse_neighbor(_neigh("192.168.1.1", MINE, 2, family=socket.AF_INET6))
        is None
    )
    head = struct.pack("=BBHiHBB", socket.AF_INET, 0, 0, 3, 1, 0, 1)
    assert (
        lan.parse_neighbor(head + _rta(lan.NDA_DST, socket.inet_aton("1.2.3.4")))
        is None
    )


def test_a_dump_that_is_not_done_yet_and_an_error() -> None:
    payloads, done = lan.parse_dump(
        _msg(lan.RTM_NEWNEIGH, _neigh("10.0.0.2", MINE, 2)), 28
    )
    assert len(payloads) == 1 and not done
    with pytest.raises(OSError):
        lan.parse_dump(_msg(lan.NLMSG_ERROR, struct.pack("=i", -1)), lan.RTM_NEWNEIGH)
    assert lan.parse_dump(_msg(lan.NLMSG_ERROR, struct.pack("=i", 0)), 28) == ([], True)
    # A length past the end stops the walk instead of reading beyond it.
    assert lan.parse_dump(struct.pack("=IH", 999, 28) + b"\0" * 10, 28) == ([], False)


def test_parses_an_address() -> None:
    head = struct.pack("=BBBBI", socket.AF_INET, 24, 0, 0, 3)
    payload = head + _rta(lan.IFA_LOCAL, socket.inet_aton("192.168.1.10"))
    assert lan.parse_address(payload) == (3, "192.168.1.10", 24)
    assert (
        lan.parse_address(struct.pack("=BBBBI", socket.AF_INET6, 64, 0, 0, 3)) is None
    )
    assert lan.parse_address(b"\0") is None
    assert lan.parse_address(head) is None


def test_default_iface_takes_the_lowest_metric(tmp_path: Path) -> None:
    table = tmp_path / "route"
    table.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\n"
        "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\n"
        "eth0\t00000000\t0101A8C0\t0003\t0\t0\t100\t00000000\n"
        "bad\t00000000\t0\t0\t0\t0\tx\t00000000\n"
    )
    assert lan.default_iface(str(table)) == "eth0"
    assert lan.default_iface(str(tmp_path / "none")) is None


def test_the_real_kernel_answers_a_dump() -> None:
    # No capability needed: this runs as an ordinary user in CI, as the sidecar does.
    assert isinstance(lan.neighbors(), list)
    found = lan.find_lan()
    assert found is None or ipaddress.IPv4Address(found.address)


def test_sweep_stays_on_the_lan() -> None:
    targets = lan.sweep_targets(LAN, ["8.8.8.8"])
    assert len(targets) == 253 and "192.168.1.10" not in targets
    assert all(ipaddress.IPv4Address(t) in LAN.network for t in targets)
    wide = lan.Lan(iface="eth0", index=2, address="10.0.0.1", prefix=16)
    assert lan.sweep_targets(
        wide, ["10.0.3.4", "8.8.8.8", "10.0.0.1", "x", "10.0.3.4"]
    ) == ["10.0.3.4"]


def test_nudge_sends_to_each_and_skips_a_refusal() -> None:
    assert lan.nudge(["127.0.0.1", "127.0.0.2"]) == 2
    assert lan.nudge(["255.255.255.255"]) == 0


def _presence(tables: list[list[Any]], macs: list[str]):
    sent: list[list[str]] = []
    reads = iter(tables)

    def send(targets: Any) -> int:
        sent.append(list(targets))
        return len(sent[-1])

    out = lan.presence(
        macs,
        [],
        lan_of=lambda: LAN,
        table=lambda: next(reads),
        send=send,
        sleep=lambda _s: None,
    )
    return out, sent


def test_presence_answers_only_for_what_was_asked() -> None:
    first = [lan.Neighbor("192.168.1.54", MINE, "delay", 3)]
    last = [
        lan.Neighbor("192.168.1.54", MINE, "reachable", 3),
        lan.Neighbor("192.168.1.60", "00:00:00:00:00:02", "reachable", 3),
        lan.Neighbor("192.168.1.61", "00:00:00:00:00:03", "failed", 3),
        # Another interface (a docker bridge) is not the house.
        lan.Neighbor("172.17.0.2", "02:42:ac:11:00:02", "reachable", 9),
    ]
    out, sent = _presence([first, last], [MINE, "00:00:00:00:00:09"])
    assert out["devices"] == [
        {"mac": MINE, "present": True, "ip": "192.168.1.54", "state": "reachable"},
        {"mac": "00:00:00:00:00:09", "present": False, "ip": None, "state": "absent"},
    ]
    assert out["others_present"] == 1
    assert "00:00:00:00:00:02" not in json.dumps(out)
    assert len(sent[0]) == 253 and "192.168.1.54" in sent[1]


def test_a_stale_memory_is_not_present_and_a_confirmed_address_wins() -> None:
    last = [
        lan.Neighbor("192.168.1.40", MINE, "stale", 3),
        lan.Neighbor("192.168.1.54", MINE, "reachable", 3),
    ]
    out, sent = _presence(
        [[lan.Neighbor("192.168.1.54", MINE, "reachable", 3)], last], [MINE]
    )
    assert out["devices"][0]["ip"] == "192.168.1.54" and out["devices"][0]["present"]
    # A device that already answered is not nudged a second time.
    assert "192.168.1.54" not in sent[1]
    out, _ = _presence([[], [lan.Neighbor("192.168.1.40", MINE, "stale", 3)]], [MINE])
    assert out["devices"][0] == {
        "mac": MINE,
        "present": False,
        "ip": "192.168.1.40",
        "state": "stale",
    }


def test_confirmed_at_the_first_read_still_counts_once_stale() -> None:
    # The entry aged from REACHABLE to STALE between the reads; the kernel won't probe
    # it again that soon, and the device has not left.
    first = [lan.Neighbor("192.168.1.54", MINE, "reachable", 3)]
    last = [lan.Neighbor("192.168.1.54", MINE, "stale", 3)]
    out, _ = _presence([first, last], [MINE])
    assert out["devices"][0]["present"] is True


def test_a_static_entry_is_not_presence() -> None:
    last = [lan.Neighbor("192.168.1.54", MINE, "permanent", 3)]
    out, _ = _presence([[], last], [MINE])
    assert out["devices"][0]["present"] is False


def test_presence_without_a_lan() -> None:
    out = lan.presence([MINE], [], lan_of=lambda: None)
    assert out["ok"] is False and "no home network" in out["error"]


# The server: the gate, then the route.


def test_gate_fails_closed() -> None:
    tok = lambda: b"secret"  # noqa: E731
    code, raw = server.gate("GET", "/healthz", "1.2.3.4", False, "", tok)
    assert code == 200 and json.loads(raw)["ok"] is True
    code, _ = server.gate(
        "POST", "/presence", "192.168.1.9", False, "Bearer secret", tok
    )
    assert code == 403
    assert (
        server.gate("POST", "/presence", "172.17.0.2", True, "Bearer nope", tok)[0]
        == 401
    )
    assert (
        server.gate("POST", "/presence", "172.17.0.2", True, "Bearer x", lambda: None)[
            0
        ]
        == 401
    )
    assert (
        server.gate("POST", "/presence", "172.17.0.2", True, "Basic secret", tok)[0]
        == 401
    )
    assert (
        server.gate("POST", "/presence", "172.17.0.2", True, "Bearer secret", tok)
        is None
    )


def test_peer_allowed_is_the_bridges_only() -> None:
    nets = lambda: [ipaddress.IPv4Network("172.17.0.0/16")]  # noqa: E731
    assert server.peer_allowed("172.17.0.5", nets)
    assert server.peer_allowed("127.0.0.1", nets)
    assert server.peer_allowed("172.17.0.1", lambda: [], own="172.17.0.1")
    assert not server.peer_allowed("192.168.1.9", nets)
    assert not server.peer_allowed("::1x", nets)


def test_bridge_networks_reads_docker_bridges_only(tmp_path: Path) -> None:
    table = tmp_path / "route"
    table.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\n"
        "br-0123456789ab\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\n"
        "br-lan\t0001A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"
        "docker1\tzz\t00000000\t0001\t0\t0\t0\t0000FFFF\n"
    )
    assert server.bridge_networks(str(table)) == [
        ipaddress.IPv4Network("172.17.0.0/16"),
        ipaddress.IPv4Network("172.18.0.0/16"),
    ]
    assert server.bridge_networks(str(tmp_path / "none")) == []


def test_bridge_address_override_and_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANWATCH_BIND", "172.17.0.1")
    assert server.bridge_address() == "172.17.0.1"
    monkeypatch.delenv("LANWATCH_BIND")
    assert server.bridge_address("nosuchif0") is None


def test_read_token(tmp_path: Path) -> None:
    path = tmp_path / "lanwatch.token"
    assert server.read_token(str(path)) is None
    path.write_text("tok\n")
    assert server.read_token(str(path)) == b"tok"


@pytest.mark.parametrize(
    ("header", "want"), [("12", 12), (None, 0), ("x", None), ("-1", None)]
)
def test_body_length(header: str | None, want: int | None) -> None:
    assert server.body_length(header) == want
    assert server.body_length(str(server.MAX_BODY + 1)) is None


def _check(
    macs: list[str], hints: list[str], sweep: bool = True, settle: float = 10.0
) -> dict[str, Any]:
    return {"ok": True, "macs": macs, "hints": hints, "sweep": sweep, "settle": settle}


@pytest.mark.parametrize(
    ("method", "path", "body", "code"),
    [
        ("GET", "/presence", b"", 404),
        ("POST", "/elsewhere", b"{}", 404),
        ("POST", "/presence", b"not json", 400),
        ("POST", "/presence", b"[]", 400),
        ("POST", "/presence", b'{"macs": []}', 400),
        ("POST", "/presence", b'{"macs": ["nope"]}', 400),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "hints": ["x"]}', 400),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "hints": [1]}', 400),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "hints": "1.2.3.4"}', 400),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "sweep": "no"}', 400),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "settle": "1"}', 400),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "settle": true}', 400),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "settle": NaN}', 400),
        (
            "POST",
            "/presence",
            b'{"macs": ["6a8a0a4fa0f0"], "settle": 1' + b"0" * 400 + b"}",
            400,
        ),
        ("POST", "/presence", b'{"macs": ["6a8a0a4fa0f0"], "wait": "no"}', 400),
    ],
)
def test_route_refuses(method: str, path: str, body: bytes, code: int) -> None:
    assert server.route(method, path, body, _check)[0] == code


def test_route_normalizes_and_dedupes() -> None:
    body = json.dumps(
        {"macs": ["6A-8A-0A-4F-A0-F0", "6a8a0a4fa0f0"], "hints": ["192.168.1.54"]}
    )
    code, raw = server.route("POST", "/presence", body.encode(), _check)
    assert code == 200
    assert json.loads(raw) == {
        "ok": True,
        "macs": ["6a:8a:0a:4f:a0:f0"],
        "hints": ["192.168.1.54"],
        "sweep": True,
        "settle": 10.0,
    }
    body = b'{"macs": ["6a8a0a4fa0f0"], "sweep": false}'
    assert (
        json.loads(server.route("POST", "/presence", body, _check)[1])["sweep"] is False
    )


def test_route_reports_a_failed_read_and_a_busy_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server, "LOCK_WAIT_S", 0.05)

    def broken(
        _m: list[str], _h: list[str], sweep: bool, settle: float
    ) -> dict[str, Any]:
        raise OSError("netlink")

    body = b'{"macs": ["6a8a0a4fa0f0"]}'
    assert server.route("POST", "/presence", body, broken)[0] == 503

    def refused(
        _m: list[str], _h: list[str], sweep: bool, settle: float
    ) -> dict[str, Any]:
        return {"ok": False}

    assert server.route("POST", "/presence", body, refused)[0] == 503
    assert server._checking.acquire(blocking=False)
    try:
        assert server.route("POST", "/presence", body, _check)[0] == 429
    finally:
        server._checking.release()


# Discover: the one route that names other devices, for the owner's picker only.


def _discover(tables: list[list[Any]], **kw: Any):
    sent: list[list[str]] = []
    reads = iter(tables)

    def send(targets: Any) -> int:
        sent.append(list(targets))
        return len(sent[-1])

    args: dict[str, Any] = {
        "lan_of": lambda: LAN,
        "table": lambda: next(reads),
        "send": send,
        "sleep": lambda _s: None,
        "names": lambda ips: {"192.168.1.30": "Living-room-TV"},
        "gateway_of": lambda _iface: "192.168.1.1",
    }
    args.update(kw)
    return lan.discover(**args), sent


def test_discover_lists_every_confirmed_device_on_the_lan() -> None:
    first = [lan.Neighbor("192.168.1.54", MINE, "reachable", 3)]
    last = [
        lan.Neighbor("192.168.1.54", MINE, "stale", 3),
        lan.Neighbor("192.168.1.30", "a8:00:00:00:00:03", "reachable", 3),
        lan.Neighbor("192.168.1.9", "a8:00:00:00:00:04", "reachable", 3),
        lan.Neighbor("192.168.1.61", "a8:00:00:00:00:05", "failed", 3),
        lan.Neighbor("192.168.1.62", "a8:00:00:00:00:06", "stale", 3),
        lan.Neighbor("172.17.0.2", "02:42:ac:11:00:02", "reachable", 9),
    ]
    out, sent = _discover([first, last])
    assert out["ok"] is True and out["gateway"] == "192.168.1.1"
    assert out["devices"] == [
        {
            "ip": "192.168.1.9",
            "mac": "a8:00:00:00:00:04",
            "private": False,
            "hostname": None,
        },
        {
            "ip": "192.168.1.30",
            "mac": "a8:00:00:00:00:03",
            "private": False,
            "hostname": "Living-room-TV",
        },
        {"ip": "192.168.1.54", "mac": MINE, "private": True, "hostname": None},
    ]
    assert len(sent[0]) == 253 and "192.168.1.54" not in sent[1]


def test_discover_without_a_lan_or_on_one_too_wide() -> None:
    out, _ = _discover([], lan_of=lambda: None)
    assert out["ok"] is False and "no home network" in out["error"]
    wide = lan.Lan(iface="eth0", index=3, address="10.0.0.10", prefix=16)
    out, sent = _discover([], lan_of=lambda: wide)
    assert out["ok"] is False and "wider" in out["error"] and sent == []


def test_private_mac_is_the_locally_administered_bit() -> None:
    assert lan.private_mac("6a:00:00:00:00:01") is True
    assert lan.private_mac("da:00:00:00:00:01") is True
    assert lan.private_mac("a8:00:00:00:00:01") is False
    assert lan.private_mac("zz") is False


def test_hostnames_keeps_quick_answers_and_drops_the_rest() -> None:
    import threading

    gate = threading.Event()

    def lookup(ip: str) -> tuple[str, list[str], list[str]]:
        if ip.endswith(".2"):
            raise socket.herror(1, "unknown host")
        if ip.endswith(".3"):
            gate.wait(5)
            return ("slow.lan", [], [])
        if ip.endswith(".4"):
            return (ip, [], [])
        return ("printer.lan.\x07", [], [])

    ips = ["192.168.1.1", "192.168.1.2", "192.168.1.3", "192.168.1.4"]
    try:
        out = lan.hostnames(ips, lookup=lookup, budget=0.3)
    finally:
        gate.set()
    assert out == {"192.168.1.1": "printer.lan"}
    assert lan.hostnames([]) == {}


def test_hostnames_share_one_pool_and_give_up_on_a_closed_one() -> None:
    from concurrent.futures import ThreadPoolExecutor

    assert lan._NAMES._max_workers == lan.NAME_WORKERS
    closed = ThreadPoolExecutor(max_workers=1)
    closed.shutdown()
    assert lan.hostnames(["192.168.1.1"], pool=closed) == {}


def test_default_gateway_reads_the_lans_default_route(tmp_path: Path) -> None:
    table = tmp_path / "route"
    table.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "docker0\t00000000\t010011AC\t0003\t0\t0\t0\t00000000\n"
        "wlan0\t0001A8C0\t00000000\t0001\t0\t0\t600\t00FFFFFF\n"
        "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\n"
    )
    assert lan.default_gateway("wlan0", str(table)) == "192.168.1.1"
    assert lan.default_gateway("eth9", str(table)) is None
    assert lan.default_gateway("wlan0", str(tmp_path / "missing")) is None


def test_route_discover_is_gated_like_presence_and_one_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server, "LOCK_WAIT_S", 0.05)

    def look() -> dict[str, Any]:
        return {"ok": True, "devices": []}

    assert server.route("POST", "/discover", b"", _check, look) == (
        200,
        b'{"ok": true, "devices": []}',
    )
    assert server.route("POST", "/discover", b"[]", _check, look)[0] == 400
    assert server.route("GET", "/discover", b"", _check, look)[0] == 404
    failed = server.route("POST", "/discover", b"{}", _check, lambda: {"ok": False})
    assert failed[0] == 503
    assert server._checking.acquire(blocking=False)
    try:
        assert server.route("POST", "/discover", b"{}", _check, look)[0] == 429
    finally:
        server._checking.release()
    # The gate runs before any route: no token, no list.
    assert server.gate("POST", "/discover", "172.17.0.5", True, "", lambda: b"s") == (
        401,
        b'{"error": "unauthorized"}',
    )


def test_a_presence_check_waits_for_a_discover_rather_than_failing() -> None:
    import threading
    import time

    started = threading.Event()

    def slow_look() -> dict[str, Any]:
        started.set()
        time.sleep(0.2)
        return {"ok": True, "devices": []}

    replies: list[int] = []
    t = threading.Thread(
        target=lambda: replies.append(
            server.route("POST", "/discover", b"{}", _check, slow_look)[0]
        )
    )
    t.start()
    assert started.wait(2)
    body = b'{"macs": ["6a8a0a4fa0f0"]}'
    # The watch's check lands mid-discover: it waits its turn and answers.
    assert server.route("POST", "/presence", body, _check)[0] == 200
    t.join(2)
    assert replies == [200]


@pytest.mark.parametrize(
    ("settle", "want"), [(1.5, 1.5), (0.01, 0.5), (60, 10.0), (3, 3.0)]
)
def test_settle_is_held_to_half_a_second_to_ten(settle: float, want: float) -> None:
    body = json.dumps({"macs": ["6a8a0a4fa0f0"], "settle": settle}).encode()
    reply = json.loads(server.route("POST", "/presence", body, _check)[1])
    assert reply["settle"] == want


def test_presence_waits_the_settle_asked_for() -> None:
    waits: list[float] = []
    reads = iter([[], [lan.Neighbor("192.168.1.54", MINE, "reachable", 3)]])
    out = lan.presence(
        [MINE],
        ["192.168.1.54"],
        lan_of=lambda: LAN,
        table=lambda: next(reads),
        send=lambda t: len(list(t)),
        sleep=waits.append,
        sweep=False,
        settle=1.5,
    )
    assert waits == [0.75, 0.75]
    assert out["devices"][0]["present"] is True


def test_a_look_that_will_not_wait_gives_way(monkeypatch: pytest.MonkeyPatch) -> None:
    body = b'{"macs": ["6a8a0a4fa0f0"], "settle": 1, "wait": false}'
    assert server.route("POST", "/presence", body, _check)[0] == 200
    assert server._checking.acquire(blocking=False)
    try:
        # A check running: refused at once, not after LOCK_WAIT_S.
        monkeypatch.setattr(server, "LOCK_WAIT_S", 30.0)
        assert server.route("POST", "/presence", body, _check)[0] == 429
    finally:
        server._checking.release()
    # Free, but someone is queued for it: the queued one goes first.
    monkeypatch.setattr(server, "_waiting", 1)
    assert server.route("POST", "/presence", body, _check)[0] == 429
    assert server._checking.acquire(blocking=False)
    server._checking.release()


def test_a_name_pool_refusing_work_is_a_503() -> None:
    def refused() -> dict[str, Any]:
        raise RuntimeError("cannot schedule new futures after shutdown")

    code, raw = server.route("POST", "/discover", b"{}", _check, refused)
    assert code == 503 and b"look the network up" in raw
