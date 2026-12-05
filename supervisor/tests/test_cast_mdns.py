"""`deploy/cast/mdns.py`: finding JStream by its DNS-SD announcement.

What is pinned: an answer with no address record is reached at the address it came
from (JStream sends none, by design), a hostile datagram is refused in bounded steps
rather than looping or crashing the sidecar, and the `/mdns/jstream` route fails closed
without the token like every other control route.
"""

from __future__ import annotations

import json
import socket
import struct

import pytest

from tests.test_cast_sidecar import FakeFleet, _load, server

mdns = _load("mdns", "mdns.py")


def _name(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"


def _rr(name: bytes, rtype: int, rdata: bytes) -> bytes:
    return name + struct.pack("!2HIH", rtype, 1, 120, len(rdata)) + rdata


def _response(*records: bytes, questions: bytes = b"", qd: int = 0) -> bytes:
    header = struct.pack("!6H", 0, 0x8400, qd, len(records), 0, 0)
    return header + questions + b"".join(records)


INSTANCE = "Studio PC._jstream._tcp.local"


def _announcement(*, with_a: bool) -> bytes:
    records = [
        _rr(_name(mdns.SERVICE), mdns.TYPE_PTR, _name(INSTANCE)),
        _rr(
            _name(INSTANCE),
            mdns.TYPE_SRV,
            struct.pack("!3H", 0, 0, 4456) + _name("studio-pc.local"),
        ),
    ]
    if with_a:
        records.append(
            _rr(_name("studio-pc.local"), mdns.TYPE_A, socket.inet_aton("192.168.1.40"))
        )
    return _response(*records)


def test_the_query_asks_for_the_service_ptr() -> None:
    packet = mdns.query_packet()
    assert struct.unpack("!6H", packet[:12]) == (0, 0, 1, 0, 0, 0)
    assert packet[12:].startswith(_name(mdns.SERVICE))
    assert packet.endswith(struct.pack("!2H", mdns.TYPE_PTR, 1))


def test_an_answer_without_an_address_uses_its_sender() -> None:
    collect = mdns.Collector()
    collect.add(mdns.parse(_announcement(with_a=False)), "192.168.1.77")
    assert collect.found() == [
        mdns.Found("Studio PC", "192.168.1.77", 4456, "studio-pc.local")
    ]


def test_an_a_record_wins_over_the_sender() -> None:
    collect = mdns.Collector()
    collect.add(mdns.parse(_announcement(with_a=True)), "10.0.0.9")
    assert [f.host for f in collect.found()] == ["192.168.1.40"]


def test_a_compressed_name_is_followed() -> None:
    service = _name(mdns.SERVICE)
    # The PTR's target is "Studio PC" + a pointer back to the service name at offset 12.
    ptr_target = bytes([9]) + b"Studio PC" + b"\xc0\x0c"
    packet = _response(_rr(service, mdns.TYPE_PTR, ptr_target))
    assert mdns.parse(packet)[0].data == INSTANCE


def test_a_pointer_loop_is_refused_not_followed_forever() -> None:
    # A name at offset 12 that points at itself.
    packet = struct.pack("!6H", 0, 0x8400, 0, 1, 0, 0) + b"\xc0\x0c"
    with pytest.raises(mdns.Malformed):
        mdns.parse(packet)


@pytest.mark.parametrize(
    "packet",
    [b"", b"\x00" * 11, _announcement(with_a=False)[:-3]],
)
def test_a_truncated_datagram_is_malformed(packet: bytes) -> None:
    with pytest.raises(mdns.Malformed):
        mdns.parse(packet)


def test_a_query_is_not_an_answer() -> None:
    assert mdns.parse(mdns.query_packet()) == []


def test_an_srv_without_a_port_is_not_listed() -> None:
    packet = _response(
        _rr(
            _name(INSTANCE),
            mdns.TYPE_SRV,
            struct.pack("!3H", 0, 0, 0) + _name("x.local"),
        )
    )
    collect = mdns.Collector()
    collect.add(mdns.parse(packet), "192.168.1.5")
    assert collect.found() == []


class FakeSocket:
    def __init__(self, replies: list[tuple[bytes, tuple[str, int]]]) -> None:
        self.replies = list(replies)
        self.sent: list[tuple[bytes, tuple[str, int]]] = []

    def sendto(self, data: bytes, address: tuple[str, int]) -> None:
        self.sent.append((data, address))

    def settimeout(self, value: float) -> None:
        return None

    def recvfrom(self, size: int) -> tuple[bytes, tuple[str, int]]:
        if self.replies:
            return self.replies.pop(0)
        raise TimeoutError

    def close(self) -> None:
        return None


def test_discover_gathers_answers_and_skips_junk() -> None:
    sock = FakeSocket(
        [
            (b"junk", ("192.168.1.9", 5353)),
            (_announcement(with_a=False), ("192.168.1.77", 5353)),
        ]
    )
    found = mdns.discover(wait_s=0.05, sock=sock)  # type: ignore[arg-type]
    assert [(f.name, f.host, f.port) for f in found] == [
        ("Studio PC", "192.168.1.77", 4456)
    ]
    assert sock.sent[0] == (mdns.query_packet(), mdns.GROUP)


def test_discover_without_a_network_is_empty() -> None:
    class Dead(FakeSocket):
        def sendto(self, data: bytes, address: tuple[str, int]) -> None:
            raise OSError("no route")

    assert mdns.discover(wait_s=0.05, sock=Dead([])) == []  # type: ignore[arg-type]


def _route(auth: str) -> tuple[int, str, bytes]:
    return server.route(
        "GET",
        "/mdns/jstream",
        auth,
        b"",
        FakeFleet(),
        server.Frames(),
        token=lambda: b"tok",
        discover=lambda: [
            mdns.Found("Studio PC", "192.168.1.77", 4456, "studio-pc.local")
        ],
    )


def test_the_route_lists_what_was_found() -> None:
    code, _, raw = _route("Bearer tok")
    assert code == 200
    assert json.loads(raw) == {
        "found": [
            {
                "name": "Studio PC",
                "host": "192.168.1.77",
                "port": 4456,
                "hostname": "studio-pc.local",
            }
        ]
    }


def test_the_route_fails_closed_without_the_token() -> None:
    assert _route("")[0] == 401


def test_a_forged_a_record_from_another_host_does_not_move_the_answer() -> None:
    collect = mdns.Collector()
    collect.add(mdns.parse(_announcement(with_a=False)), "192.168.1.77")
    forged = _response(
        _rr(_name("studio-pc.local"), mdns.TYPE_A, socket.inet_aton("192.168.1.66"))
    )
    collect.add(mdns.parse(forged), "192.168.1.66")
    assert [f.host for f in collect.found()] == ["192.168.1.77"]


def test_two_senders_claiming_one_name_are_both_listed() -> None:
    collect = mdns.Collector()
    collect.add(mdns.parse(_announcement(with_a=False)), "192.168.1.77")
    collect.add(mdns.parse(_announcement(with_a=False)), "192.168.1.66")
    assert sorted(f.host for f in collect.found()) == ["192.168.1.66", "192.168.1.77"]


def test_a_shown_name_is_one_printable_label() -> None:
    assert mdns.label_of("Studio\x07 PC\n._jstream._tcp.local") == "Studio PC"
    assert len(mdns.label_of("x" * 500)) == 63
