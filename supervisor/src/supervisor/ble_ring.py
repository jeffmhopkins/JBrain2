"""Ring one of the owner's Tile trackers from the box's own Bluetooth radio.

Like `ble_scan`, two halves in one module. `ring()` and `main()` run INSIDE a throwaway
container (`python -m supervisor.ble_ring --address A --address-type random`) and print
one JSON line; `BleScans.ring` (in `ble_scan`) starts that container under the same
one-radio lock as a scan. Stdlib only, for the same reason: the helper runs the
supervisor's own image, and the box has no BlueZ we can rely on.

The connection is the kernel's own, not BlueZ's: an L2CAP socket on the ATT fixed
channel (CID 4) makes the kernel open the LE link, so this module speaks ATT itself
(find the two Tile characteristics, turn on notifications, write commands) without
bluetoothd.

On top of ATT runs Tile's TOA/MEP command channel, ported from tile-ble-ha (MIT,
github.com/jose1711/tile-ble-ha, `toa_protocol.py` and `ring_ble.py`, itself a port of
node-tile and the Tile app, verified there on live trackers): read the Tile's info,
authenticate with a random challenge, open a channel whose every command carries a
4-byte HMAC tag keyed from the Tile's `auth_key`, finish the handshake, then ask for a
song. The key arrives in the environment (`JBRAIN_TILE_KEY`), not on the command line
where any process on the host could read it; root or docker access can still read it
for the seconds the helper lives. It never leaves in the output.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import ctypes
import errno
import fcntl
import hashlib
import hmac
import json
import os
import select
import signal
import socket
import struct
import sys
import time
from collections.abc import Callable, Iterator
from typing import Any

from supervisor.ble_scan import AF_BLUETOOTH, BTPROTO_HCI, HCIDEVDOWN, HCIDEVUP

BTPROTO_L2CAP = 0
ATT_CID = 4
BDADDR_LE_PUBLIC = 1
BDADDR_LE_RANDOM = 2
KEY_ENV = "JBRAIN_TILE_KEY"
# The kernel's Bluetooth management channel, where bluetoothd would turn LE on.
HCI_CHANNEL_CONTROL = 3
MGMT_INDEX_NONE = 0xFFFF
MGMT_OP_SET_LE = 0x000D

# ATT opcodes (Bluetooth Core, Vol 3, Part F).
ERROR_RSP = 0x01
MTU_REQ, MTU_RSP = 0x02, 0x03
FIND_INFO_REQ, FIND_INFO_RSP = 0x04, 0x05
READ_BY_TYPE_REQ, READ_BY_TYPE_RSP = 0x08, 0x09
WRITE_REQ, WRITE_RSP = 0x12, 0x13
NOTIFY, INDICATE, CONFIRM = 0x1B, 0x1D, 0x1E
WRITE_CMD = 0x52
# A request the peer sends us: we host no attributes, so each is refused politely.
PEER_REQUESTS = frozenset(
    {0x02, 0x04, 0x06, 0x08, 0x0A, 0x0C, 0x0E, 0x10, 0x12, 0x16, 0x18, 0x20}
)
CHARACTERISTIC = 0x2803
CCCD = 0x2902
OUR_MTU = 185


def uuid128(text: str) -> bytes:
    """A 128-bit UUID as it appears on the air: little-endian."""
    return bytes.fromhex(text.replace("-", ""))[::-1]


MEP_COMMAND = uuid128("9d410018-35d6-f4dd-ba60-e7bd8dc491c0")
MEP_RESPONSE = uuid128("9d410019-35d6-f4dd-ba60-e7bd8dc491c0")

# TOA command and response prefixes, named as the Tile app names them.
CMD_OPEN_CHANNEL, CMD_TDI, CMD_AUTH = 16, 19, 20
CMD_SONG, CMD_PPM, CMD_ADV_INT, CMD_TKA, CMD_READY_ACK = 5, 6, 7, 8, 18
CMD_TDG, CMD_TCU, CMD_TIME, CMD_TFC = 10, 12, 13, 15
RSP_READY, RSP_SONG, RSP_ADV_INT, RSP_TKA = 1, 7, 9, 10
RSP_TDG, RSP_TCU, RSP_OPEN_CHANNEL, RSP_TDI, RSP_AUTH = 12, 14, 18, 20, 21
PRE_AUTH = frozenset({CMD_OPEN_CHANNEL, CMD_TDI, CMD_AUTH, 21})
TDI_FIELDS = ((0, 2), (1, 3), (2, 4), (3, 5))  # (availability bit, request) per field
# (byte, bit) in the READY reply's feature map; a byte past 2 skips one, as the app
# does.
FEATURES = {
    "SONG": (0, 3), "PPM": (0, 4), "ADV_INT": (0, 5), "TDG": (1, 2), "TCU": (1, 4),
    "TIME": (1, 5), "TFC": (2, 0), "TPFS": (2, 1), "TSD": (3, 1),
}  # fmt: skip
VOLUMES = {"low": b"\x01\x01", "medium": b"\x01\x02", "high": b"\x01\x03"}
TCU_LOW_DUTY = struct.pack("<HHHH", 288, 304, 4, 600)
TILE_EPOCH = 1451606400  # 2016-01-01, the Tile clock's zero
RING_MIN_S, RING_MAX_S = 2, 30
# How long one connect waits for the Tile. A Tile at rest sends a connectable advert
# only every several seconds (the owner's keys: one in an 8 s scan, 2026-12-28), and the
# kernel has to catch one of those to connect, so 15 s timed out on the keys every time
# while the busier badge got through on its second try. tile-ble-ha waits 35 s.
CONNECT_WAIT_S = 35.0
# The whole ring's budget past the song: two connects, the handshake, the slack. Kept
# under the helper container's own timeout (`BleScans.ring`, seconds + 120).
DEADLINE_SLACK_S = 100
# The kernel's monitor channel (what btmon reads): every command and event on the radio,
# so a connect that fails shows which step the controller or the Tile refused.
HCI_CHANNEL_MONITOR = 2
HCI_DEV_NONE = 0xFFFF
SO_RCVBUFFORCE = 33
TRACE_LINES = 12


class RingError(RuntimeError):
    pass


class RingTimeout(RingError):
    """The whole ring's deadline: never retried."""


def generate_hmac(secret: bytes, *parts: bytes | int) -> bytes:
    """HMAC-SHA256 over the parts joined and zero-padded to 32 bytes, as the Tile app
    does."""
    msg = b"".join(p if isinstance(p, bytes) else bytes([p]) for p in parts)
    if len(msg) > 32:
        raise RingError("HMAC input longer than 32 bytes")
    return hmac.new(secret, msg.ljust(32, b"\0"), hashlib.sha256).digest()


def feature(features: bytes, name: str) -> bool:
    byte, bit = FEATURES[name]
    if byte > 2:
        byte += 1
    return byte < len(features) and bool(features[byte] & (1 << bit))


def pre_auth_frame(prefix: int, data: bytes, token: bytes) -> bytes:
    if prefix not in PRE_AUTH:
        raise RingError(f"prefix {prefix} is not a pre-auth command")
    return b"\0" + token + bytes([prefix]) + data


def cid_frame(prefix: int, data: bytes, channel: int, nonce: int, key: bytes) -> bytes:
    payload = bytes([prefix]) + data
    mic = generate_hmac(key, struct.pack("<q", nonce), 1, len(payload), payload)[:4]
    return bytes([channel]) + payload + mic


def parse_frame(
    raw: bytes, token: bytes, channel: int | None
) -> tuple[int, bytes] | None:
    """(TOA prefix, payload) of a frame from the Tile, its MIC stripped; None if not
    ours."""
    if not raw:
        return None
    if raw[0] == 0:
        if len(raw) < 6 or raw[1:5] not in (b"\xff\xff\xff\xff", token):
            return None
        return raw[5], raw[6:]
    if channel is not None and raw[0] == channel and len(raw) >= 2:
        body = raw[2:]
        return raw[1], body[:-4] if len(body) >= 4 else body
    return None


def sockaddr_l2(address: str, address_type: int) -> bytes:
    raw = bytes(int(b, 16) for b in reversed(address.split(":")))
    if len(raw) != 6:
        raise RingError(f"bad Bluetooth address {address!r}")
    return struct.pack("<HH6sHBx", AF_BLUETOOTH, 0, raw, ATT_CID, address_type)


class Link:
    """One ATT bearer over the kernel's L2CAP socket. Only what ringing needs."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.notes: list[bytes] = []

    @classmethod
    def open(
        cls,
        address: str,
        address_type: int,
        timeout_s: float,
        trace: HciTrace | None = None,
    ) -> Link:
        sock = socket.socket(AF_BLUETOOTH, socket.SOCK_SEQPACKET, BTPROTO_L2CAP)
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            local = struct.pack(
                "<HH6sHBx", AF_BLUETOOTH, 0, bytes(6), ATT_CID, BDADDR_LE_PUBLIC
            )
            if libc.bind(sock.fileno(), ctypes.c_char_p(local), len(local)) != 0:
                raise _os_error("bind")
            sock.setblocking(False)
            peer = sockaddr_l2(address, address_type)
            if libc.connect(sock.fileno(), ctypes.c_char_p(peer), len(peer)) != 0:
                err = ctypes.get_errno()
                if err not in (errno.EINPROGRESS, errno.EAGAIN):
                    raise OSError(err, os.strerror(err))
                # Waits on the radio trace too, read as it comes: a full queue would
                # drop the newest packets, the connect's own outcome among them.
                watch = [trace.sock] if trace is not None and trace.sock else []
                deadline = time.monotonic() + timeout_s
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise RingError("the Tile didn't accept a connection in time")
                    readable, ready, _ = select.select(watch, [sock], [], left)
                    if readable and trace is not None:
                        trace.drain()
                    if ready:
                        break
                err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if err:
                    raise OSError(err, os.strerror(err))
        except BaseException:
            sock.close()
            raise
        return cls(sock)

    def close(self) -> None:
        self.sock.close()

    def send(self, pdu: bytes) -> None:
        self.sock.send(pdu)

    def _recv(self, timeout_s: float) -> bytes | None:
        ready, _, _ = select.select([self.sock], [], [], max(timeout_s, 0))
        if not ready:
            return None
        pdu = self.sock.recv(1024)
        if not pdu:
            raise RingError("the Tile closed the connection")
        return pdu

    def pump(self, timeout_s: float) -> bytes | None:
        """One PDU that is a response to us, filing notifications and answering the
        peer's own requests on the way; None when nothing came."""
        deadline = time.monotonic() + timeout_s
        while (pdu := self._recv(deadline - time.monotonic())) is not None:
            op = pdu[0]
            if op in (NOTIFY, INDICATE):
                if op == INDICATE:
                    self.send(bytes([CONFIRM]))
                self.notes.append(pdu[1:])
            elif op == MTU_REQ:
                self.send(struct.pack("<BH", MTU_RSP, OUR_MTU))
            elif op in PEER_REQUESTS:
                self.send(struct.pack("<BBHB", ERROR_RSP, op, 0, 0x06))
            else:
                return pdu
        return None

    def request(self, pdu: bytes, want: int, timeout_s: float = 5.0) -> bytes | None:
        """Send a request; its response, or None for an error response."""
        self.send(pdu)
        deadline = time.monotonic() + timeout_s
        while (left := deadline - time.monotonic()) > 0:
            rsp = self.pump(left)
            if rsp is None:
                break
            if rsp[0] == want:
                return rsp
            if rsp[0] == ERROR_RSP and len(rsp) >= 2 and rsp[1] == pdu[0]:
                return None
        raise RingError(f"no answer to ATT request 0x{pdu[0]:02x}")

    def characteristics(self) -> list[tuple[int, int, int, bytes]]:
        """(declaration handle, properties, value handle, UUID) of every
        characteristic."""
        out: list[tuple[int, int, int, bytes]] = []
        start = 1
        while start <= 0xFFFF:
            rsp = self.request(
                struct.pack("<BHHH", READ_BY_TYPE_REQ, start, 0xFFFF, CHARACTERISTIC),
                READ_BY_TYPE_RSP,
            )
            if rsp is None or len(rsp) < 2 or rsp[1] < 7:
                break
            size, last = rsp[1], start
            for i in range(2, len(rsp) - size + 1, size):
                decl, props, value = struct.unpack_from("<HBH", rsp, i)
                out.append((decl, props, value, rsp[i + 5 : i + size]))
                last = decl
            if last < start:
                break
            start = last + 1
        return out

    def cccd(self, value_handle: int, end: int) -> int:
        """The notification switch of a characteristic, found by Find Information; the
        handle after the value when the Tile won't say, which is where it nearly always
        is."""
        rsp = self.request(
            struct.pack("<BHH", FIND_INFO_REQ, value_handle + 1, end), FIND_INFO_RSP
        )
        if rsp is not None and len(rsp) >= 2 and rsp[1] == 1:
            for i in range(2, len(rsp) - 3, 4):
                handle, kind = struct.unpack_from("<HH", rsp, i)
                if kind == CCCD:
                    return handle
        return value_handle + 1


def _os_error(what: str) -> OSError:
    err = ctypes.get_errno()
    return OSError(err, f"{what}: {os.strerror(err)}")


class Ringer:
    """Tile's TOA handshake and the ring command, over any `Link`-shaped bearer."""

    def __init__(
        self,
        link: Link,
        command: int,
        response: int,
        auth_key: bytes,
        *,
        log: Callable[[str], None],
        rand: Callable[[int], bytes] = os.urandom,
    ) -> None:
        self.link = link
        self.command = command
        self.response = response
        self.auth_key = auth_key
        self.log = log
        self.rand = rand
        self.token = rand(4)
        self.channel: int | None = None
        self.key: bytes = b""
        self.nonce = 0
        self.features = b""
        self.tdg_done = False

    def _write(self, frame: bytes) -> None:
        self.link.send(struct.pack("<BH", WRITE_CMD, self.command) + frame)

    def _frames(self, timeout_s: float) -> Iterator[tuple[int, bytes]]:
        deadline = time.monotonic() + timeout_s
        while True:
            while self.link.notes:
                note = self.link.notes.pop(0)
                if len(note) < 2 or struct.unpack_from("<H", note)[0] != self.response:
                    continue
                frame = parse_frame(note[2:], self.token, self.channel)
                if frame is not None:
                    yield frame
            left = deadline - time.monotonic()
            if left <= 0:
                return
            self.link.pump(min(left, 0.5))

    def wait(self, prefix: int, timeout_s: float = 10.0) -> bytes:
        for got, data in self._frames(timeout_s):
            if got == prefix:
                return data
            self._unsolicited(got, data)
        raise RingError(f"the Tile didn't answer (waiting for TOA {prefix})")

    def settle(
        self, timeout_s: float, until: Callable[[], bool] = lambda: False
    ) -> None:
        """Answer the Tile's own messages for a while, or until `until` holds."""
        for got, data in self._frames(timeout_s):
            self._unsolicited(got, data)
            if until():
                return

    def _unsolicited(self, prefix: int, data: bytes) -> None:
        if prefix == RSP_TDG and data[:1] == b"\x01":
            self.tdg_done = True
        elif prefix == RSP_TKA and data[:1] == b"\x03":
            self.cid(CMD_TKA, b"\x03")  # the Tile's keep-alive check

    def pre_auth(self, prefix: int, data: bytes, wait: int | None = None) -> bytes:
        self._write(pre_auth_frame(prefix, data, self.token))
        return self.wait(wait) if wait is not None else b""

    def cid(
        self, prefix: int, data: bytes, wait: int | None = None, timeout_s: float = 10.0
    ) -> bytes:
        if self.channel is None:
            raise RingError("no channel open")
        self.nonce += 1
        self._write(cid_frame(prefix, data, self.channel, self.nonce, self.key))
        return self.wait(wait, timeout_s) if wait is not None else b""

    def authenticate(self) -> None:
        avail = self.pre_auth(CMD_TDI, b"\x01", wait=RSP_TDI)
        for bit, req in TDI_FIELDS:
            if avail and avail[0] & (1 << bit):
                self.pre_auth(CMD_TDI, bytes([req]), wait=RSP_TDI)
        self.log("info read")
        rand_a = self.rand(14)
        self.pre_auth(CMD_AUTH, rand_a, wait=RSP_AUTH)
        opened = self.pre_auth(CMD_OPEN_CHANNEL, rand_a, wait=RSP_OPEN_CHANNEL)
        if not opened:
            raise RingError("the Tile opened no channel")
        channel, data = opened[0], opened[1:]
        self.key = generate_hmac(self.auth_key, rand_a, data, channel, self.token)[:16]
        self.channel = channel
        self.log("channel open")
        ready = self.cid(CMD_READY_ACK, bytes([19]), wait=RSP_READY)
        nonce_data = ready[1:]
        self.features = (
            (nonce_data[:3] + nonce_data[7:]) if len(nonce_data) >= 7 else nonce_data
        )
        self.log(f"ready, features {self.features.hex()}")
        if feature(self.features, "TFC"):
            self.cid(CMD_TFC, b"\x01")
        elif feature(self.features, "TDG"):
            self.cid(CMD_TDG, b"\x01")
        else:
            raise RingError("the Tile offers neither handshake the app knows")
        # The Tile sends its diagnostics in chunks; the last one ends the handshake.
        self.settle(10.0, until=lambda: self.tdg_done)
        self.log("diagnostics done" if self.tdg_done else "no diagnostics; going on")
        if feature(self.features, "PPM"):
            self.cid(CMD_PPM, b"")
        if feature(self.features, "ADV_INT"):
            self._tolerant(CMD_ADV_INT, b"\x02", RSP_ADV_INT, 10.0)
        if feature(self.features, "TCU"):
            self._tolerant(CMD_TCU, b"\x03" + TCU_LOW_DUTY, RSP_TCU, 15.0)
        if feature(self.features, "TIME"):
            self.cid(
                CMD_TIME, b"\x03" + struct.pack("<q", int(time.time()) - TILE_EPOCH)
            )
        if feature(self.features, "TPFS"):
            self._tolerant(CMD_SONG, b"\x06", RSP_SONG, 5.0)
        self.log("authenticated")

    def _tolerant(self, prefix: int, data: bytes, wait: int, timeout_s: float) -> None:
        # Asked by the app on the way in, but only the ring's own answer matters here.
        try:
            self.cid(prefix, data, wait=wait, timeout_s=timeout_s)
        except RingTimeout:
            raise
        except RingError:
            self.log(f"no answer to TOA {prefix}; going on")

    def ring(self, volume: bytes, seconds: int) -> None:
        payload = volume + (bytes([seconds]) if feature(self.features, "TSD") else b"")
        self.cid(CMD_SONG, b"\x02" + payload, wait=RSP_SONG)
        self.log("ringing")
        # Hold the link while it plays: some Tiles stop when the phone (here, the box)
        # goes.
        self.settle(seconds + 1.0)


def _adapter_up(dev_id: int) -> tuple[bool, str]:
    """Bring the adapter up fresh; True when it was down, so it can be put back down.
    Powering up resets the controller, which clears the legacy-or-extended command set
    an earlier raw scan locked it into. The kernel connects with the extended set, so a
    controller still locked to legacy likely refuses the kernel's connect scan: on the
    box's first ring (2026-12-28) the radio was already up and both connects timed out.
    An adapter found up is cycled for the same reset and left up; one the cycle left
    down raises, rather than spend the connects on a dead radio. The second value is
    the step's words."""
    try:
        hci = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI)
    except OSError as exc:
        return False, f"radio: no socket ({exc.strerror or exc})"
    try:
        try:
            fcntl.ioctl(hci.fileno(), HCIDEVUP, dev_id)
            return True, "radio powered up"
        except OSError as exc:
            if exc.errno != errno.EALREADY:
                return False, f"radio: couldn't power up ({exc.strerror or exc})"
        try:
            fcntl.ioctl(hci.fileno(), HCIDEVDOWN, dev_id)
            fcntl.ioctl(hci.fileno(), HCIDEVUP, dev_id)
        except OSError as exc:
            raise RingError(
                f"couldn't reset the radio ({exc.strerror or exc})"
            ) from exc
        return False, "radio reset"
    finally:
        hci.close()


def _adapter_down(dev_id: int) -> None:
    with contextlib.suppress(OSError):
        hci = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI)
        try:
            fcntl.ioctl(hci.fileno(), HCIDEVDOWN, dev_id)
        finally:
            hci.close()


def mgmt_set_le(dev_id: int, timeout_s: float = 2.0) -> str:
    """Turn on the kernel's LE switch through the management channel. bluetoothd
    normally does this; without it the kernel refuses an LE connection (ECONNREFUSED)
    even though a raw scan still hears everything. The step's words, for the log."""
    try:
        sock = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI)
    except OSError as exc:
        return f"LE switch: no socket ({exc})"
    try:
        addr = struct.pack("<HHH", AF_BLUETOOTH, MGMT_INDEX_NONE, HCI_CHANNEL_CONTROL)
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.bind(sock.fileno(), ctypes.c_char_p(addr), len(addr)) != 0:
            return f"LE switch: {_os_error('bind').strerror}"
        sock.send(struct.pack("<HHHB", MGMT_OP_SET_LE, dev_id, 1, 1))
        deadline = time.monotonic() + timeout_s
        while (left := deadline - time.monotonic()) > 0:
            ready, _, _ = select.select([sock], [], [], left)
            if not ready:
                break
            pkt = sock.recv(512)
            if len(pkt) < 9:
                continue
            event, index, _length, opcode, status = struct.unpack_from("<HHHHB", pkt)
            if index == dev_id and opcode == MGMT_OP_SET_LE and event in (1, 2):
                return (
                    "LE on" if status == 0 else f"LE switch refused (status {status})"
                )
        return "LE switch: no answer"
    except OSError as exc:
        return f"LE switch: {exc}"
    finally:
        sock.close()


LE_COMMANDS = {
    0x0C03: "reset",
    0x200B: "set scan parameters",
    0x200C: "scan enable",
    0x200D: "create connection",
    0x200E: "cancel connection",
    0x2010: "clear accept list",
    0x2011: "add to accept list",
    0x2041: "set extended scan parameters",
    0x2042: "extended scan enable",
    0x2043: "extended create connection",
}
LE_CONNECTED = {0x01: "connection complete", 0x0A: "enhanced connection complete"}


class HciTrace:
    """What the radio did while connecting, read from the kernel's monitor channel and
    folded into a few step lines. Adverts are only counted; nothing here is named."""

    def __init__(self, sock: socket.socket | None, dev_id: int) -> None:
        self.sock = sock
        self.dev_id = dev_id
        self.kept: list[tuple[int, bytes]] = []

    @classmethod
    def open(cls, dev_id: int) -> HciTrace:
        try:
            sock = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI)
        except OSError:
            return cls(None, dev_id)
        addr = struct.pack("<HHH", AF_BLUETOOTH, HCI_DEV_NONE, HCI_CHANNEL_MONITOR)
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.bind(sock.fileno(), ctypes.c_char_p(addr), len(addr)) != 0:
            sock.close()
            return cls(None, dev_id)
        # Headroom for a busy room between reads; FORCE (NET_ADMIN, which the helper
        # has) passes rmem_max.
        for opt in (SO_RCVBUFFORCE, socket.SO_RCVBUF):
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, opt, 2 << 20)
                break
        sock.setblocking(False)
        return cls(sock, dev_id)

    def drain(self) -> None:
        """Read what has queued, keeping this adapter's packets."""
        if self.sock is None:
            return
        while True:
            try:
                pkt = self.sock.recv(1024)
            except OSError:  # BlockingIOError once the queue is empty
                return
            if len(pkt) < 6:
                continue
            opcode, index, _length = struct.unpack_from("<HHH", pkt)
            if index == self.dev_id:
                self.kept.append((opcode, pkt[6:]))

    def take(self) -> list[str]:
        """The lines since the last take, so each connect attempt gets its own."""
        if self.sock is None:
            return ["radio trace: unavailable"]
        self.drain()
        packets, self.kept = self.kept, []
        return fold_trace(packets)

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None


def fold_trace(
    packets: Iterator[tuple[int, bytes]] | list[tuple[int, bytes]],
) -> list[str]:
    """Monitor packets (2 a command sent, 3 an event) as short lines, repeats folded."""
    seen: list[list[Any]] = []  # [line, times], a repeat folded into the one before
    adverts = 0

    def say(line: str) -> None:
        if seen and seen[-1][0] == line:
            seen[-1][1] += 1
        else:
            seen.append([line, 1])

    for kind, data in packets:
        if kind == 2 and len(data) >= 2:
            op = struct.unpack_from("<H", data)[0]
            if op in LE_COMMANDS:
                say(f"hci: {LE_COMMANDS[op]}")
        elif kind == 3 and len(data) >= 2:
            event, body = data[0], data[2:]
            if event == 0x0E and len(body) >= 4:
                op, status = struct.unpack_from("<H", body, 1)[0], body[3]
                if status and op in LE_COMMANDS:
                    say(f"hci: {LE_COMMANDS[op]} refused (0x{status:02x})")
            elif event == 0x0F and len(body) >= 4:
                status, op = body[0], struct.unpack_from("<H", body, 2)[0]
                if status and op in LE_COMMANDS:
                    say(f"hci: {LE_COMMANDS[op]} refused (0x{status:02x})")
            elif event == 0x3E and body:
                sub = body[0]
                if sub in (0x02, 0x0D) and len(body) >= 2:
                    adverts += body[1]  # one event can carry several reports
                elif sub in LE_CONNECTED and len(body) >= 2:
                    say(f"hci: {LE_CONNECTED[sub]}, status 0x{body[1]:02x}")
            elif event == 0x05 and len(body) >= 4:
                say(f"hci: disconnected, reason 0x{body[3]:02x}")
    lines = [f"{line} (x{n})" if n > 1 else line for line, n in seen][:TRACE_LINES]
    lines.append(f"hci: {adverts} advert reports while connecting")
    return lines


def ring(
    address: str,
    address_type: int,
    auth_key: bytes,
    *,
    volume: str,
    seconds: int,
    dev_id: int = 0,
) -> dict[str, Any]:
    steps: list[str] = []
    out: dict[str, Any] = {"ok": False, "rang": False, "steps": steps}

    # Inside the container's own limit, so a stuck ring still reaches `finally` and puts
    # the radio back down; a kill from outside would leave it up for good.
    def _late(_sig: int, _frame: object) -> None:
        raise RingTimeout("the ring ran out of time")

    signal.signal(signal.SIGALRM, _late)
    signal.alarm(seconds + DEADLINE_SLACK_S)
    raised = False
    link: Link | None = None
    try:
        raised, step = _adapter_up(dev_id)
        steps.append(step)
        steps.append(mgmt_set_le(dev_id))
        trace = HciTrace.open(dev_id)
        try:
            for attempt in (1, 2):
                try:
                    link = Link.open(
                        address, address_type, timeout_s=CONNECT_WAIT_S, trace=trace
                    )
                    steps.extend(trace.take())
                    break
                except (OSError, RingError) as exc:
                    steps.extend(trace.take())
                    if attempt == 2 or isinstance(exc, RingTimeout):
                        raise
                    steps.append(f"connect failed ({exc}); trying again")
                    time.sleep(1.0)
        finally:
            trace.close()
        assert link is not None
        steps.append("connected")
        try:
            link.request(struct.pack("<BH", MTU_REQ, OUR_MTU), MTU_RSP)
        except RingTimeout:
            raise
        except RingError:
            steps.append("no MTU answer; going on with the default")
        chars = link.characteristics()
        handles = {uuid: (props, value) for _decl, props, value, uuid in chars}
        if MEP_COMMAND not in handles or MEP_RESPONSE not in handles:
            raise RingError(
                f"no Tile command channel among {len(chars)} characteristics"
            )
        command = handles[MEP_COMMAND][1]
        props, response = handles[MEP_RESPONSE]
        after = sorted(decl for decl, _p, _v, _u in chars if decl > response)
        switch = link.cccd(response, (after[0] - 1) if after else 0xFFFF)
        # Notify when the Tile offers it, else indicate (each confirmed in `pump`).
        on = 1 if props & 0x10 or not props & 0x20 else 2
        if link.request(struct.pack("<BHH", WRITE_REQ, switch, on), WRITE_RSP) is None:
            raise RingError("the Tile refused notifications")
        steps.append("found its command channel")
        ringer = Ringer(link, command, response, auth_key, log=steps.append)
        ringer.authenticate()
        ringer.ring(VOLUMES[volume], seconds)
        out.update(ok=True, rang=True)
    except (OSError, RingError) as exc:
        out["error"] = str(exc)
    except Exception as exc:  # an odd PDU must still return the steps
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if link is not None:
            link.close()
        signal.alarm(0)
        if raised:
            _adapter_down(dev_id)
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--address", required=True)
    p.add_argument("--address-type", choices=("public", "random"), default="random")
    p.add_argument("--volume", choices=tuple(VOLUMES), default="high")
    p.add_argument("--seconds", type=int, default=8)
    p.add_argument("--dev", type=int, default=0)
    a = p.parse_args(argv)
    key = os.environ.pop(KEY_ENV, "")
    try:
        auth_key = base64.b64decode(key, validate=True)
    except ValueError:
        auth_key = b""
    if not auth_key:
        sys.stdout.write(
            json.dumps({"ok": False, "rang": False, "error": "no Tile key given"})
            + "\n"
        )
        return
    kind = BDADDR_LE_PUBLIC if a.address_type == "public" else BDADDR_LE_RANDOM
    seconds = min(max(a.seconds, RING_MIN_S), RING_MAX_S)
    result = ring(
        a.address, kind, auth_key, volume=a.volume, seconds=seconds, dev_id=a.dev
    )
    sys.stdout.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
