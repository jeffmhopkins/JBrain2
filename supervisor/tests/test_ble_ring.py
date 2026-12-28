"""Ringing a Tile: the TOA frames against tile-ble-ha's live captures, the whole
handshake against a fake Tile that checks every command's HMAC tag, ATT discovery over
a real SEQPACKET socket, and the /ble/ring route."""

from __future__ import annotations

import base64
import contextlib
import errno
import os
import socket
import struct
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from supervisor import ble_ring, ble_scan
from supervisor.app import create_app
from supervisor.ble_ring import Link, Ringer, RingError
from supervisor.ble_scan import BleScanBusyError, BleScans
from supervisor.config import Settings
from tests.conftest import AUTH, TOKEN, FakeGateway
from tests.test_ble_scan import (
    ADDR,
    TILE_AD,
    _Client,
    _Container,
    _ext_report,
    _legacy_report,
)

KEY = bytes(range(16))
CMD, RSP = 0x0021, 0x0023
CHANNEL = 0x07
CHANNEL_DATA = bytes([9, 8, 7, 6, 5])


def test_frames_match_the_live_captures() -> None:
    # tile-ble-ha, captured off real trackers.
    token = bytes.fromhex("9468bf40")
    assert ble_ring.pre_auth_frame(19, b"\x01", token).hex() == "009468bf401301"
    assert ble_ring.TCU_LOW_DUTY.hex() == "2001300104005802"
    with pytest.raises(RingError):
        ble_ring.pre_auth_frame(5, b"", token)


def test_the_feature_map_skips_a_byte_past_the_third() -> None:
    assert ble_ring.feature(bytes([0, 0, 1, 0]), "TFC")
    assert ble_ring.feature(bytes([0, 0x10, 0, 0]), "TCU")
    assert ble_ring.feature(bytes([0, 0, 0, 0, 0x02]), "TSD")
    assert not ble_ring.feature(bytes([0, 0, 0, 0x02]), "TSD")


def test_frames_from_the_tile_are_told_apart() -> None:
    token = b"\x01\x02\x03\x04"
    assert ble_ring.parse_frame(b"\0" + token + b"\x14\x01\x3f", token, None) == (
        20,
        b"\x01\x3f",
    )
    assert ble_ring.parse_frame(b"\0" + b"\xff" * 4 + b"\x14", token, None) == (20, b"")
    assert ble_ring.parse_frame(b"\0" + b"\x09" * 4 + b"\x14", token, None) is None
    assert ble_ring.parse_frame(bytes([7, 14, 3, 1, 2, 3, 4]), token, 7) == (
        14,
        b"\x03",
    )
    assert ble_ring.parse_frame(bytes([8, 14, 3]), token, 7) is None
    assert ble_ring.parse_frame(b"", token, 7) is None


def test_an_address_packs_reversed_into_a_sockaddr() -> None:
    raw = ble_ring.sockaddr_l2("06:0D:8C:B5:1E:E2", ble_ring.BDADDR_LE_RANDOM)
    assert len(raw) == 14
    assert raw[4:10] == bytes([0xE2, 0x1E, 0xB5, 0x8C, 0x0D, 0x06])
    assert struct.unpack_from("<HB", raw, 10) == (ble_ring.ATT_CID, 2)
    with pytest.raises(RingError):
        ble_ring.sockaddr_l2("06:0D", 2)


class FakeTile:
    """A Tile on the far side of the ATT link: answers each TOA step, and refuses any
    channel command whose HMAC tag is not keyed from `KEY` with the next nonce."""

    def __init__(self, *, features: bytes, tdg: bool = True) -> None:
        self.notes: list[bytes] = []
        self.features = features
        self.tdg = tdg
        self.token = b""
        self.rand_a = b""
        self.key = b""
        self.nonce = 0
        self.bad_tags = 0
        self.rang: list[bytes] = []
        self.seen: list[int] = []

    def pump(self, _timeout_s: float) -> None:
        return None

    def _notify(self, frame: bytes) -> None:
        self.notes.append(struct.pack("<H", RSP) + frame)

    def _open(self, prefix: int, data: bytes) -> None:
        self._notify(b"\0" + self.token + bytes([prefix]) + data)

    def _cid(self, prefix: int, data: bytes) -> None:
        self._notify(bytes([CHANNEL, prefix]) + data + b"TAGS")

    def send(self, pdu: bytes) -> None:
        op, handle = pdu[0], struct.unpack_from("<H", pdu, 1)[0]
        assert op == ble_ring.WRITE_CMD and handle == CMD
        frame = pdu[3:]
        if frame[0] == 0:
            self.token, prefix, data = frame[1:5], frame[5], frame[6:]
            self.seen.append(prefix)
            if prefix == 19 and data == b"\x01":
                self._open(20, b"\x01")  # only the Tile ID is available
            elif prefix == 19:
                self._open(20, data[:1] + b"\xaa\xbb")
            elif prefix == 20:
                self.rand_a = data
                self._open(21, bytes(14))
            elif prefix == 16:
                assert data == self.rand_a
                self.key = ble_ring.generate_hmac(
                    KEY, self.rand_a, CHANNEL_DATA, CHANNEL, self.token
                )[:16]
                self._open(18, bytes([CHANNEL]) + CHANNEL_DATA)
            return
        assert frame[0] == CHANNEL
        payload, tag = frame[1:-4], frame[-4:]
        self.nonce += 1
        want = ble_ring.generate_hmac(
            self.key, struct.pack("<q", self.nonce), 1, len(payload), payload
        )[:4]
        if tag != want:
            self.bad_tags += 1
            return
        prefix, data = payload[0], payload[1:]
        self.seen.append(prefix)
        if prefix == 18:
            # maxPayload, then info (3), nonceB (4), the rest of the feature map.
            info, rest = self.features[:3], self.features[3:]
            self._cid(1, b"\x14" + info + b"NNNN" + rest)
        elif prefix == 10 and self.tdg:
            self._cid(10, b"\x03")  # the keep-alive check, answered mid-handshake
            self._cid(12, b"\x00chunk")
            self._cid(12, b"\x01last")
        elif prefix == 5 and data[:1] == b"\x02":
            self.rang.append(data[1:])
            self._cid(7, b"\x02")


# SONG, TDG; TSD (byte 3 → index 4).
FEATURES = bytes([0x08, 0x04, 0x00, 0x00, 0x02])


def _ringer(tile: FakeTile) -> tuple[Ringer, list[str]]:
    steps: list[str] = []
    ringer = Ringer(tile, CMD, RSP, KEY, log=steps.append)  # pyright: ignore[reportArgumentType]
    return ringer, steps


def test_the_handshake_and_the_ring_carry_good_tags() -> None:
    tile = FakeTile(features=FEATURES)
    ringer, steps = _ringer(tile)
    ringer.settle = lambda timeout_s, until=lambda: False: Ringer.settle(  # type: ignore[method-assign]
        ringer, min(timeout_s, 0.05), until
    )
    ringer.authenticate()
    ringer.ring(ble_ring.VOLUMES["high"], 8)
    assert tile.bad_tags == 0
    assert tile.rang == [b"\x01\x03\x08"]
    # Info, challenge, channel; then the ready ack, diagnostics, the keep-alive
    # answer, the song.
    assert tile.seen[:4] == [19, 19, 20, 16]
    assert tile.seen[4:] == [18, 10, 8, 5]
    assert "diagnostics done" in steps and "ringing" in steps


def test_a_tile_without_timed_songs_gets_no_seconds_byte() -> None:
    tile = FakeTile(features=bytes([0x08, 0x04, 0x00]))
    ringer, _ = _ringer(tile)
    ringer.settle = lambda timeout_s, until=lambda: False: Ringer.settle(  # type: ignore[method-assign]
        ringer, min(timeout_s, 0.05), until
    )
    ringer.authenticate()
    ringer.ring(ble_ring.VOLUMES["medium"], 8)
    assert tile.rang == [b"\x01\x02"]


def test_a_tile_offering_no_known_handshake_is_refused() -> None:
    ringer, _ = _ringer(FakeTile(features=bytes([0x08, 0x00, 0x00])))
    with pytest.raises(RingError, match="neither handshake"):
        ringer.authenticate()


def test_a_silent_tile_times_out_in_words() -> None:
    class Mute(FakeTile):
        def send(self, pdu: bytes) -> None: ...

    ringer, _ = _ringer(Mute(features=FEATURES))
    with pytest.raises(RingError, match="didn't answer"):
        ringer.wait(20, timeout_s=0.05)


def _uuid_entry(decl: int, value: int, uuid: bytes) -> bytes:
    return struct.pack("<HBH", decl, 0x1C, value) + uuid


def _serve(
    peer: socket.socket, script: list[tuple[int, bytes]], answered: list[bytes]
) -> threading.Thread:
    """Answer each request whose opcode matches the next script line, keeping what
    the link answered to the peer's own requests."""

    def run() -> None:
        for op, answer in script:
            pdu = peer.recv(512)
            while pdu[0] != op:
                answered.append(pdu)
                pdu = peer.recv(512)
            peer.send(answer)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_discovery_finds_both_characteristics_and_the_switch() -> None:
    ours, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    first = bytes([ble_ring.READ_BY_TYPE_RSP, 21])
    first += _uuid_entry(0x20, CMD, ble_ring.MEP_COMMAND)
    first += _uuid_entry(0x22, RSP, ble_ring.MEP_RESPONSE)
    answered: list[bytes] = []
    t = _serve(
        peer,
        [
            (ble_ring.READ_BY_TYPE_REQ, first),
            (
                ble_ring.READ_BY_TYPE_REQ,
                struct.pack("<BBHB", ble_ring.ERROR_RSP, 0x08, 0x23, 0x0A),
            ),
            (
                ble_ring.FIND_INFO_REQ,
                bytes([ble_ring.FIND_INFO_RSP, 1])
                + struct.pack("<HH", 0x24, ble_ring.CCCD),
            ),
        ],
        answered,
    )
    # The peer's own MTU request, answered on the way.
    peer.send(struct.pack("<BH", ble_ring.MTU_REQ, 247))
    link = Link(ours)
    chars = link.characteristics()
    assert [(d, p, v) for d, p, v, _ in chars] == [(0x20, 0x1C, CMD), (0x22, 0x1C, RSP)]
    assert link.cccd(RSP, 0xFFFF) == 0x24
    t.join(2)
    assert answered == [struct.pack("<BH", ble_ring.MTU_RSP, ble_ring.OUR_MTU)]


def test_notifications_and_indications_are_filed_and_peer_requests_refused() -> None:
    ours, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    link = Link(ours)
    peer.send(bytes([ble_ring.NOTIFY]) + struct.pack("<H", RSP) + b"x")
    peer.send(bytes([ble_ring.INDICATE]) + struct.pack("<H", RSP) + b"y")
    peer.send(bytes([0x10, 1, 0, 0xFF, 0xFF, 0x00, 0x28]))  # a read-by-group request
    assert link.pump(0.1) is None
    assert link.notes == [struct.pack("<H", RSP) + b"x", struct.pack("<H", RSP) + b"y"]
    assert peer.recv(8) == bytes([ble_ring.CONFIRM])
    assert peer.recv(8) == struct.pack("<BBHB", ble_ring.ERROR_RSP, 0x10, 0, 0x06)


def test_a_request_nobody_answers_fails_in_words() -> None:
    ours, _peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with pytest.raises(RingError, match="no answer"):
        Link(ours).request(bytes([ble_ring.MTU_REQ, 0, 1]), ble_ring.MTU_RSP, 0.05)


def test_no_key_rings_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    ble_ring.main(["--address", "06:0D:8C:B5:1E:E2"])
    assert '"no Tile key given"' in capsys.readouterr().out


def test_the_scan_says_whether_an_address_is_random() -> None:
    random = _legacy_report(ADDR, TILE_AD, -61)  # address type 1
    public = bytearray(random)
    public[3] = 0x00
    public = bytes(public)
    assert ble_scan.parse_le_reports(public)[0][3] is False
    assert ble_scan.parse_le_reports(random)[0][3] is True
    tally = ble_scan.Tally()
    tally.add("06:0D:8C:B5:1E:E2", -60, TILE_AD, 0.1, random=False)
    assert tally.report()["tiles"][0]["address_type"] == "public"


def test_the_scan_counts_adverts_that_invite_a_connection() -> None:
    held = bytearray(_legacy_report(ADDR, TILE_AD, -61))
    held[2] = 0x03  # ADV_NONCONN_IND: a Tile another device is connected to
    response = bytearray(held)
    response[2] = 0x04
    assert ble_scan.parse_le_reports(_legacy_report(ADDR, TILE_AD, -61))[0][4] is True
    assert ble_scan.parse_le_reports(bytes(held))[0][4] is False
    assert ble_scan.parse_le_reports(bytes(response))[0][4] is None
    assert ble_scan.parse_le_reports(_ext_report(ADDR, TILE_AD, -61))[0][4] is True
    ext = bytearray(_ext_report(ADDR, TILE_AD, -61))
    ext[2] = 0x10  # legacy, not connectable
    assert ble_scan.parse_le_reports(bytes(ext))[0][4] is False
    tally = ble_scan.Tally()
    for conn in (True, False, False, None):
        tally.add("06:0D:8C:B5:1E:E2", -60, TILE_AD, 0.1, connectable=conn)
    tile = tally.report()["tiles"][0]
    assert (tile["connectable"], tile["not_connectable"]) == (1, 2)


def test_the_ring_helper_gets_its_key_by_environment_not_argv() -> None:
    fake = _Client(_Container(b'{"ok": true, "rang": true}\n'))
    key = base64.b64encode(KEY).decode()
    out = BleScans(fake).ring(  # pyright: ignore[reportArgumentType]
        "06:0D:8C:B5:1E:E2", "random", key, volume="high", seconds=8
    )
    kw = fake.containers.kwargs
    assert out == {"ok": True, "rang": True}
    assert kw["environment"] == {"JBRAIN_TILE_KEY": key}
    assert key not in " ".join(kw["command"])
    assert kw["command"][1:3] == ["-m", "supervisor.ble_ring"]
    assert kw["network_mode"] == "host" and kw["cap_drop"] == ["ALL"]


def test_a_ring_waits_for_no_scan() -> None:
    scans = BleScans(_Client(_Container(b"{}")))  # pyright: ignore[reportArgumentType]
    assert scans._lock.acquire()
    with pytest.raises(BleScanBusyError):
        scans.ring("06:0D:8C:B5:1E:E2", "random", "a" * 24, volume="high", seconds=8)


class _FakeRings(BleScans):
    def __init__(self, result: dict[str, Any] | Exception) -> None:
        self.result = result
        self.asked: list[tuple[Any, ...]] = []

    def ring(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        self.asked.append((*args, kwargs))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


BODY = {"address": "06:0D:8C:B5:1E:E2", "auth_key": base64.b64encode(KEY).decode()}


def test_route_rings(gateway: FakeGateway) -> None:
    rings = _FakeRings({"ok": True, "rang": True})
    app = create_app(
        Settings(supervisor_token=TOKEN), gateway, watch_api=False, ble=rings
    )
    with TestClient(app) as c:
        resp = c.post("/ble/ring", json=BODY, headers=AUTH)
        assert resp.status_code == 200 and resp.json()["rang"] is True
        assert c.post("/ble/ring", json=BODY).status_code == 401
        bad = {**BODY, "address": "06:0D; rm -rf /"}
        assert c.post("/ble/ring", json=bad, headers=AUTH).status_code == 422
        assert (
            c.post("/ble/ring", json={**BODY, "seconds": 300}, headers=AUTH).status_code
            == 422
        )
    assert rings.asked[0][:3] == ("06:0D:8C:B5:1E:E2", "random", BODY["auth_key"])


def test_route_busy_is_409_and_missing_is_503(gateway: FakeGateway) -> None:
    busy = _FakeRings(BleScanBusyError("busy"))
    app = create_app(
        Settings(supervisor_token=TOKEN), gateway, watch_api=False, ble=busy
    )
    with TestClient(app) as c:
        assert c.post("/ble/ring", json=BODY, headers=AUTH).status_code == 409
    app = create_app(Settings(supervisor_token=TOKEN), gateway, watch_api=False)
    with TestClient(app) as c:
        assert c.post("/ble/ring", json=BODY, headers=AUTH).status_code == 503


def test_the_le_switch_always_answers_in_words() -> None:
    # No Bluetooth here: the step still reads as words, never a raise.
    assert ble_ring.mgmt_set_le(0, timeout_s=0.05).startswith("LE")


def test_an_odd_failure_still_returns_the_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_a: Any, **_k: Any) -> Link:
        raise struct.error("odd PDU")

    monkeypatch.setattr(ble_ring, "_adapter_up", lambda _d: (False, "radio reset"))
    monkeypatch.setattr(ble_ring, "mgmt_set_le", lambda _d: "LE on")
    monkeypatch.setattr(Link, "open", broken)
    monkeypatch.setattr(ble_ring.HciTrace, "open", lambda d: ble_ring.HciTrace(None, d))
    out = ble_ring.ring("06:0D:8C:B5:1E:E2", 2, KEY, volume="high", seconds=3)
    assert out["ok"] is False and out["error"] == "error: odd PDU"
    assert out["steps"] == ["radio reset", "LE on"]


def test_a_stuck_ring_runs_out_of_time_and_puts_the_radio_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    downed: list[int] = []

    def stuck(*_a: Any, **_k: Any) -> Link:
        import time

        time.sleep(5)
        raise AssertionError("not reached")

    monkeypatch.setattr(ble_ring, "DEADLINE_SLACK_S", -1)
    monkeypatch.setattr(ble_ring, "_adapter_up", lambda _d: (True, "radio powered up"))
    monkeypatch.setattr(ble_ring, "_adapter_down", downed.append)
    monkeypatch.setattr(ble_ring, "mgmt_set_le", lambda _d: "LE on")
    monkeypatch.setattr(Link, "open", stuck)
    monkeypatch.setattr(ble_ring.HciTrace, "open", lambda d: ble_ring.HciTrace(None, d))
    out = ble_ring.ring("06:0D:8C:B5:1E:E2", 2, KEY, volume="high", seconds=2)
    assert out["error"] == "the ring ran out of time"
    assert downed == [0]
    assert out["steps"] == ["radio powered up", "LE on", "radio trace: unavailable"]


class _FakeIoctl:
    def __init__(self, up_fails: list[int | None]) -> None:
        self.calls: list[str] = []
        self.up_fails = up_fails

    def __call__(self, _fd: int, request: int, _dev: int) -> int:
        name = "up" if request == ble_ring.HCIDEVUP else "down"
        self.calls.append(name)
        if name == "up" and self.up_fails:
            err = self.up_fails.pop(0)
            if err is not None:
                raise OSError(err, os.strerror(err))
        return 0


def _hci_socket(monkeypatch: pytest.MonkeyPatch, ioctl: _FakeIoctl) -> None:
    class Sock:
        def fileno(self) -> int:
            return 3

        def close(self) -> None:
            pass

    monkeypatch.setattr(
        ble_ring, "socket", SimpleNamespace(socket=lambda *_a: Sock(), SOCK_RAW=3)
    )
    monkeypatch.setattr(ble_ring.fcntl, "ioctl", ioctl)


def test_a_down_radio_is_powered_up_and_owned(monkeypatch: pytest.MonkeyPatch) -> None:
    ioctl = _FakeIoctl([None])
    _hci_socket(monkeypatch, ioctl)
    assert ble_ring._adapter_up(0) == (True, "radio powered up")
    assert ioctl.calls == ["up"]


def test_a_radio_already_up_is_cycled_to_clear_the_scan_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ioctl = _FakeIoctl([errno.EALREADY, None])
    _hci_socket(monkeypatch, ioctl)
    assert ble_ring._adapter_up(0) == (False, "radio reset")
    assert ioctl.calls == ["up", "down", "up"]


def test_a_refused_power_up_is_said_and_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ioctl = _FakeIoctl([errno.EPERM])
    _hci_socket(monkeypatch, ioctl)
    raised, step = ble_ring._adapter_up(0)
    assert raised is False and step.startswith("radio: couldn't power up")
    assert ioctl.calls == ["up"]


def test_a_cycle_that_leaves_the_radio_down_stops_the_ring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ioctl = _FakeIoctl([errno.EALREADY, errno.EIO])
    _hci_socket(monkeypatch, ioctl)
    with pytest.raises(RingError, match="couldn't reset the radio"):
        ble_ring._adapter_up(0)
    ioctl.up_fails[:] = [errno.EALREADY, errno.EIO]
    monkeypatch.setattr(ble_ring, "mgmt_set_le", lambda _d: "LE on")
    out = ble_ring.ring("06:0D:8C:B5:1E:E2", 2, KEY, volume="high", seconds=3)
    assert out["ok"] is False and "couldn't reset the radio" in out["error"]
    assert out["steps"] == []


def test_no_bluetooth_socket_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any) -> None:
        raise OSError(errno.EAFNOSUPPORT, "no family")

    monkeypatch.setattr(ble_ring, "socket", SimpleNamespace(socket=refuse, SOCK_RAW=3))
    assert ble_ring._adapter_up(0) == (False, "radio: no socket (no family)")


def test_an_extended_scan_response_says_nothing_about_connecting() -> None:
    ext = bytearray(_ext_report(ADDR, TILE_AD, -61))
    ext[2] = 0x1B  # legacy scan response to a connectable advert
    assert ble_scan.parse_le_reports(bytes(ext))[0][4] is None


def _cmd(op: int) -> tuple[int, bytes]:
    return 2, struct.pack("<HB", op, 0)


def _event(code: int, body: bytes) -> tuple[int, bytes]:
    return 3, bytes([code, len(body)]) + body


def test_the_radio_trace_folds_what_the_controller_did() -> None:
    advert = _event(0x3E, bytes([0x02, 1]) + bytes(20))
    lines = ble_ring.fold_trace(
        [
            _cmd(0x2041),
            _cmd(0x2042),
            advert,
            advert,
            _cmd(0x2042),
            _cmd(0x2042),
            _cmd(0x0405),  # not an LE step: left out
            # Command Status: extended create connection refused, Command Disallowed.
            _event(0x0F, struct.pack("<BBH", 0x0C, 1, 0x2043)),
            # Command Complete that succeeded: says nothing.
            _event(0x0E, struct.pack("<BHB", 1, 0x2041, 0)),
            _event(0x0E, struct.pack("<BHB", 1, 0x2011, 0x07)),
            _event(0x3E, bytes([0x0A, 0x3E]) + bytes(30)),
            _event(0x05, struct.pack("<BHB", 0, 0x40, 0x08)),
            (3, b"\x0e"),  # truncated: skipped
        ]
    )
    assert lines == [
        "hci: set extended scan parameters",
        "hci: extended scan enable (x3)",
        "hci: extended create connection refused (0x0c)",
        "hci: add to accept list refused (0x07)",
        "hci: enhanced connection complete, status 0x3e",
        "hci: disconnected, reason 0x08",
        "hci: 2 advert reports while connecting",
    ]


def test_the_radio_trace_reads_only_its_own_adapter() -> None:
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        mine = struct.pack("<HHH", 2, 0, 3) + struct.pack("<HB", 0x200D, 0)
        other = struct.pack("<HHH", 2, 1, 3) + struct.pack("<HB", 0x200C, 0)
        b.send(other)
        b.send(mine)
        b.send(b"\x00")  # shorter than a header
        a.setblocking(False)
        trace = ble_ring.HciTrace(a, 0)
        assert trace.take() == [
            "hci: create connection",
            "hci: 0 advert reports while connecting",
        ]
        # Each attempt gets only what came after the last take.
        b.send(struct.pack("<HHH", 3, 0, 4) + bytes([0x3E, 3, 0x02, 2, 0]))
        assert trace.take() == ["hci: 2 advert reports while connecting"]
        trace.close()
        assert trace.sock is None
    finally:
        b.close()


def test_a_trace_that_cannot_open_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any) -> None:
        raise OSError(errno.EAFNOSUPPORT, "no family")

    monkeypatch.setattr(ble_ring, "socket", SimpleNamespace(socket=refuse, SOCK_RAW=3))
    trace = ble_ring.HciTrace.open(0)
    assert trace.take() == ["radio trace: unavailable"]
    trace.drain()
    trace.close()


def test_a_trace_whose_bind_fails_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []

    class Sock:
        def fileno(self) -> int:
            return 3

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(
        ble_ring, "socket", SimpleNamespace(socket=lambda *_a: Sock(), SOCK_RAW=3)
    )
    monkeypatch.setattr(
        ble_ring.ctypes, "CDLL", lambda *_a, **_k: SimpleNamespace(bind=lambda *_b: -1)
    )
    assert ble_ring.HciTrace.open(0).take() == ["radio trace: unavailable"]
    assert closed == [True]


def test_the_trace_is_read_while_a_connect_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    stuck, other = socket.socketpair()
    try:
        # A connect that never completes: its socket's send buffer is full, so it never
        # turns writable, as a Tile that never answers.
        stuck.setblocking(False)
        with contextlib.suppress(BlockingIOError):
            while True:
                stuck.send(b"x" * 65536)
        real_socket = socket.socket
        monkeypatch.setattr(
            ble_ring.socket,
            "socket",
            lambda *a_, **k_: (
                stuck
                if a_ and a_[0] == ble_ring.AF_BLUETOOTH
                else real_socket(*a_, **k_)
            ),
        )
        libc = SimpleNamespace(bind=lambda *_a: 0, connect=lambda *_a: -1)
        monkeypatch.setattr(ble_ring.ctypes, "CDLL", lambda *_a, **_k: libc)
        monkeypatch.setattr(ble_ring.ctypes, "get_errno", lambda: errno.EINPROGRESS)
        a.setblocking(False)
        trace = ble_ring.HciTrace(a, 0)
        b.send(struct.pack("<HHH", 2, 0, 3) + struct.pack("<HB", 0x2043, 0))
        with pytest.raises(RingError, match="in time"):
            Link.open("06:0D:8C:B5:1E:E2", 2, timeout_s=0.3, trace=trace)
        # Read during the wait, before the connect gave up.
        assert trace.kept == [(2, struct.pack("<HB", 0x2043, 0))]
    finally:
        for s_ in (b, other):
            s_.close()


def test_a_connect_waits_as_long_as_a_slow_tile_needs() -> None:
    # Two waits, the handshake and the song fit the deadline, and the deadline fits the
    # helper container's own limit (`BleScans.ring`, seconds + 120).
    assert ble_ring.CONNECT_WAIT_S >= 30
    assert 2 * ble_ring.CONNECT_WAIT_S + 20 < ble_ring.DEADLINE_SLACK_S < 120
