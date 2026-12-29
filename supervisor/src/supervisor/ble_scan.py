"""A one-shot Bluetooth LE scan of the box's own adapter, looking for Tile trackers.

Two halves in one module. `scan()` and `main()` run INSIDE a throwaway container
(`python -m supervisor.ble_scan --seconds N`) and print one JSON line; `BleScans`
runs in the supervisor and starts that container. Stdlib only, because the helper
image is the supervisor's own and the box has no BlueZ tools we can rely on.

Raw HCI rather than BlueZ over D-Bus: whether the host runs bluetoothd is unknown
(and it is a host step to install, CLAUDE.md #10), while a raw HCI socket needs only
the kernel's btusb driver, which the box already binds to its MediaTek radio. A
Bluetooth socket exists only in the host's network namespace (the kernel refuses
AF_BLUETOOTH anywhere else), so the helper runs with host networking, and with
NET_RAW to send HCI commands and NET_ADMIN to bring a downed adapter up.

Privacy is decided HERE, before anything leaves the helper: a device that is not a
Tile is only counted, never named. A Tile's address and its 0xFEED service data are
kept, because the rotating privateId inside that data is what later tells the
owner's own Tiles from anyone else's; nothing in this module stores anything.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import fcntl
import json
import os
import select
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from supervisor.self_image import (
    SELF_IMAGE_HELPER_HEALTHCHECK,
    SELF_IMAGE_HELPER_LABELS,
)

if TYPE_CHECKING:
    import docker

HCI_COMMAND_PKT = 0x01
HCI_EVENT_PKT = 0x04
EVT_CMD_COMPLETE = 0x0E
EVT_CMD_STATUS = 0x0F
EVT_LE_META = 0x3E
LE_ADV_REPORT = 0x02
LE_EXT_ADV_REPORT = 0x0D
OGF_LE = 0x08
OCF_SET_SCAN_PARAMS = 0x000B
OCF_SET_SCAN_ENABLE = 0x000C
OCF_SET_EXT_SCAN_PARAMS = 0x0041
OCF_SET_EXT_SCAN_ENABLE = 0x0042
# _IOW('H', 201, int): the kernel's HCIDEVUP.
HCIDEVUP = 0x400448C9
HCIDEVDOWN = 0x400448CA
# Linux's own numbers, spelled out: the python:3.12-slim image the helper runs is
# built without BlueZ headers, so its `socket` module has no Bluetooth constants and
# cannot parse a Bluetooth address — the bind goes through libc instead.
AF_BLUETOOTH = 31
BTPROTO_HCI = 1
SOL_HCI = 0
HCI_FILTER = 2

# 16-bit UUIDs the Bluetooth SIG assigned to Tile, Inc. 0xFEED carries the
# privateId the owner's account keys can match; 0xFEEC is the older one.
TILE_UUIDS = frozenset({0xFEED, 0xFEEC})
# 30 ms window in a 30 ms interval: listen all the time, since a Tile advertises
# only every couple of seconds and a short scan must not miss it.
SCAN_UNITS = 0x0030
SCAN_MIN_S = 3
SCAN_MAX_S = 60


def opcode(ocf: int) -> int:
    return (OGF_LE << 10) | ocf


def command_packet(ocf: int, params: bytes) -> bytes:
    return (
        bytes([HCI_COMMAND_PKT]) + struct.pack("<HB", opcode(ocf), len(params)) + params
    )


def parse_ad(data: bytes) -> dict[str, Any]:
    """The advertising payload's length-type-value fields that matter here. A field
    whose length runs past the end ends the walk: a malformed advert is still counted,
    it just says less."""
    uuids: set[int] = set()
    service_data: dict[int, bytes] = {}
    name: str | None = None
    i = 0
    while i < len(data):
        length = data[i]
        if length == 0 or i + 1 + length > len(data):
            break
        kind, value = data[i + 1], data[i + 2 : i + 1 + length]
        if kind in (0x02, 0x03):
            uuids.update(
                struct.unpack_from("<H", value, j)[0]
                for j in range(0, len(value) - 1, 2)
            )
        elif kind == 0x16 and len(value) >= 2:
            uuid = struct.unpack_from("<H", value)[0]
            uuids.add(uuid)
            service_data[uuid] = value[2:]
        elif kind in (0x08, 0x09):
            name = value.decode("utf-8", errors="replace")
        i += 1 + length
    return {"uuids": uuids, "service_data": service_data, "name": name}


def _addr(raw: bytes) -> str:
    return ":".join(f"{b:02X}" for b in reversed(raw))


def parse_le_meta(payload: bytes) -> list[tuple[str, int, bytes]]:
    """(address, rssi, advert data) for each report in one LE meta event, legacy or
    extended. Anything truncated is dropped rather than guessed at."""
    return [(a, r, d) for a, r, d, _random, _conn in parse_le_reports(payload)]


def parse_le_reports(
    payload: bytes,
) -> list[tuple[str, int, bytes, bool, bool | None]]:
    """`parse_le_meta` plus whether each address is a random one, which a connection
    to it (ringing, `ble_ring`) has to name, and whether the advert invites a
    connection (None for a scan response, which says neither). A Tile already held by
    another device, such as its phone app, advertises without inviting one."""
    if not payload:
        return []
    sub, rest = payload[0], payload[1:]
    out: list[tuple[str, int, bytes, bool, bool | None]] = []
    if not rest:
        return out
    count, i = rest[0], 1
    for _ in range(count):
        if sub == LE_ADV_REPORT:
            if i + 9 > len(rest):
                break
            event = rest[i]
            # ADV_IND and ADV_DIRECT_IND invite a connection; 4 is a scan response.
            connectable: bool | None = None if event == 4 else event in (0, 1)
            kind = rest[i + 1]
            addr = rest[i + 2 : i + 8]
            dlen = rest[i + 8]
            data = rest[i + 9 : i + 9 + dlen]
            if i + 10 + dlen > len(rest):
                break
            rssi = struct.unpack_from("<b", rest, i + 9 + dlen)[0]
            i += 10 + dlen
        elif sub == LE_EXT_ADV_REPORT:
            if i + 24 > len(rest):
                break
            props = struct.unpack_from("<H", rest, i)[0]
            # Bit 0 is "connectable", bit 3 "scan response".
            connectable = None if props & 0x08 else bool(props & 0x01)
            kind = rest[i + 2]
            addr = rest[i + 3 : i + 9]
            rssi = struct.unpack_from("<b", rest, i + 13)[0]
            dlen = rest[i + 23]
            data = rest[i + 24 : i + 24 + dlen]
            if len(data) < dlen:
                break
            i += 24 + dlen
        else:
            return out
        # 0 public, 1 random, 2 and 3 the same resolved from a private one.
        out.append((_addr(addr), rssi, data, kind in (1, 3), connectable))
    return out


@dataclass
class Sighting:
    address: str
    first_s: float
    last_s: float
    rssi: list[int] = field(default_factory=list)
    name: str | None = None
    service_data: dict[int, str] = field(default_factory=dict)
    tile: bool = False
    random: bool = True
    connectable: int = 0
    not_connectable: int = 0


class Tally:
    """Every advert heard, folded per address. Kept separate from the socket so the
    privacy rule (non-Tiles are counted, never named) is testable on its own."""

    def __init__(self) -> None:
        self.seen: dict[str, Sighting] = {}
        self.adverts = 0

    def add(
        self,
        address: str,
        rssi: int,
        data: bytes,
        at_s: float,
        random: bool = True,
        connectable: bool | None = None,
    ) -> None:
        self.adverts += 1
        ad = parse_ad(data)
        s = self.seen.get(address)
        if s is None:
            s = self.seen[address] = Sighting(address, at_s, at_s)
        s.last_s = at_s
        s.random = random
        if connectable is True:
            s.connectable += 1
        elif connectable is False:
            s.not_connectable += 1
        # 127 is the spec's "RSSI not available".
        if rssi != 127:
            s.rssi.append(rssi)
        if ad["name"]:
            s.name = ad["name"]
        if ad["uuids"] & TILE_UUIDS:
            s.tile = True
        for uuid, value in ad["service_data"].items():
            if uuid in TILE_UUIDS:
                s.service_data[uuid] = value.hex()

    def report(self) -> dict[str, Any]:
        tiles = [s for s in self.seen.values() if s.tile]
        tiles.sort(key=lambda s: -max(s.rssi, default=-128))
        return {
            "adverts": self.adverts,
            "devices": len(self.seen),
            "other_devices": len(self.seen) - len(tiles),
            "tiles": [
                {
                    "address": s.address,
                    "address_type": "random" if s.random else "public",
                    "rssi_max": max(s.rssi, default=None),
                    "rssi_median": sorted(s.rssi)[len(s.rssi) // 2] if s.rssi else None,
                    "heard": len(s.rssi),
                    # Adverts that did and didn't invite a connection: a Tile heard
                    # only without is held by another device and can't be rung.
                    "connectable": s.connectable,
                    "not_connectable": s.not_connectable,
                    "first_s": round(s.first_s, 1),
                    "last_s": round(s.last_s, 1),
                    "name": s.name,
                    "service_data": {f"{k:04x}": v for k, v in s.service_data.items()},
                }
                for s in tiles
            ],
        }


def adapters(sys_root: Path = Path("/sys")) -> list[dict[str, Any]]:
    """Each hci device the kernel has, and whether rfkill is holding the radio off —
    the first thing to know when a scan hears nothing."""
    blocked: dict[str, bool] = {}
    for rf in sorted((sys_root / "class/rfkill").glob("rfkill*")):
        with contextlib.suppress(OSError):
            if (rf / "type").read_text().strip() == "bluetooth":
                soft = (rf / "soft").read_text().strip() == "1"
                hard = (rf / "hard").read_text().strip() == "1"
                blocked[(rf / "name").read_text().strip()] = soft or hard
    out = []
    for hci in sorted((sys_root / "class/bluetooth").glob("hci*")):
        if ":" in hci.name:
            continue
        out.append(
            {
                "name": hci.name,
                "rfkill_blocked": blocked.get(hci.name, any(blocked.values())),
            }
        )
    return out


def _bind_hci(sock: socket.socket, dev_id: int) -> None:
    # struct sockaddr_hci { sa_family_t family; u16 dev; u16 channel; }, channel 0 =
    # the raw channel, which shares the adapter with the kernel instead of taking it.
    addr = struct.pack("<HHH", AF_BLUETOOTH, dev_id, 0)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.bind(sock.fileno(), ctypes.c_char_p(addr), len(addr)) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


class _Hci:
    def __init__(self, dev_id: int) -> None:
        self.sock = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HCI)
        self.dev_id = dev_id
        # True only when this scan powered the adapter up, so `close` can put it back
        # the way it found it. EALREADY (already up) and a refusal both leave it alone.
        self.raised = False
        with contextlib.suppress(OSError):
            fcntl.ioctl(self.sock.fileno(), HCIDEVUP, dev_id)
            self.raised = True
        _bind_hci(self.sock, dev_id)
        events = (1 << EVT_CMD_COMPLETE) | (1 << EVT_CMD_STATUS)
        flt = struct.pack(
            "<IIIH2x", 1 << HCI_EVENT_PKT, events, 1 << (EVT_LE_META - 32), 0
        )
        self.sock.setsockopt(SOL_HCI, HCI_FILTER, flt)
        self.pending: list[bytes] = []

    def close(self) -> None:
        if self.raised:
            with contextlib.suppress(OSError):
                fcntl.ioctl(self.sock.fileno(), HCIDEVDOWN, self.dev_id)
        self.sock.close()

    def command(self, ocf: int, params: bytes, timeout_s: float = 2.0) -> int | None:
        """Send one LE command and return its status byte, or None if no answer came.
        Adverts that arrive while waiting are kept for the scan loop."""
        self.sock.send(command_packet(ocf, params))
        want = opcode(ocf)
        deadline = time.monotonic() + timeout_s
        while (left := deadline - time.monotonic()) > 0:
            ready, _, _ = select.select([self.sock], [], [], left)
            if not ready:
                break
            pkt = self.sock.recv(1024)
            if len(pkt) < 3 or pkt[0] != HCI_EVENT_PKT:
                continue
            evt, body = pkt[1], pkt[3:]
            if evt == EVT_CMD_COMPLETE and len(body) >= 4:
                if struct.unpack_from("<H", body, 1)[0] == want:
                    return body[3]
            elif evt == EVT_CMD_STATUS and len(body) >= 4:
                if struct.unpack_from("<H", body, 2)[0] == want:
                    return body[0]
            elif evt == EVT_LE_META:
                self.pending.append(body)
        return None


def _start(hci: _Hci) -> tuple[str, list[str]]:
    """Turn on a passive scan: a Tile's 0xFEED data is in the advert itself, so the
    box never needs to transmit. Legacy commands first, the extended set when the
    controller refuses those (it disallows mixing once the kernel has used the
    extended ones). If both refuse, the kernel is likely already scanning, and its
    reports reach a raw socket all the same, so listening still goes ahead."""
    notes: list[str] = []
    hci.command(OCF_SET_SCAN_ENABLE, b"\x00\x00")
    legacy = struct.pack("<BHHBB", 0x00, SCAN_UNITS, SCAN_UNITS, 0x00, 0x00)
    st = hci.command(OCF_SET_SCAN_PARAMS, legacy)
    if st == 0 and hci.command(OCF_SET_SCAN_ENABLE, b"\x01\x00") == 0:
        return "legacy", notes
    notes.append(f"legacy scan refused (status {st})")
    hci.command(OCF_SET_EXT_SCAN_ENABLE, b"\x00" * 6)
    ext = struct.pack("<BBBBHH", 0x00, 0x00, 0x01, 0x00, SCAN_UNITS, SCAN_UNITS)
    st = hci.command(OCF_SET_EXT_SCAN_PARAMS, ext)
    if st == 0 and hci.command(OCF_SET_EXT_SCAN_ENABLE, b"\x01\x00" + b"\x00" * 4) == 0:
        return "extended", notes
    notes.append(
        f"extended scan refused (status {st}); listening to whatever is scanning"
    )
    return "listen_only", notes


def scan(seconds: float, dev_id: int = 0) -> dict[str, Any]:
    found = adapters()
    out: dict[str, Any] = {"adapters": found, "seconds": seconds, "ok": False}
    try:
        hci = _Hci(dev_id)
    except OSError as exc:
        out["error"] = f"cannot open hci{dev_id}: {exc.strerror or exc}"
        if exc.errno == errno.EAFNOSUPPORT:
            out["error"] += " (not in the host network namespace?)"
        return out
    tally = Tally()
    t0 = time.monotonic()
    mode = "listen_only"
    try:
        mode, notes = _start(hci)
        out.update(mode=mode, notes=notes)
        while (left := seconds - (time.monotonic() - t0)) > 0:
            while hci.pending:
                for addr, rssi, data, rnd, conn in parse_le_reports(hci.pending.pop(0)):
                    tally.add(addr, rssi, data, time.monotonic() - t0, rnd, conn)
            ready, _, _ = select.select([hci.sock], [], [], min(left, 0.5))
            if not ready:
                continue
            pkt = hci.sock.recv(1024)
            if len(pkt) > 3 and pkt[0] == HCI_EVENT_PKT and pkt[1] == EVT_LE_META:
                for addr, rssi, data, rnd, conn in parse_le_reports(pkt[3:]):
                    tally.add(addr, rssi, data, time.monotonic() - t0, rnd, conn)
    except OSError as exc:
        # A downed or rfkill-blocked radio fails its first send with ENETDOWN. The
        # adapter list is what explains that, so it must still reach the caller.
        out.update(tally.report(), error=f"hci{dev_id} stopped answering: {exc}")
        return out
    finally:
        with contextlib.suppress(OSError):
            if mode == "legacy":
                hci.command(OCF_SET_SCAN_ENABLE, b"\x00\x00")
            elif mode == "extended":
                hci.command(OCF_SET_EXT_SCAN_ENABLE, b"\x00" * 6)
        hci.close()
    out.update(tally.report(), ok=True)
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=float, default=15.0)
    p.add_argument("--dev", type=int, default=0)
    a = p.parse_args(argv)
    seconds = min(max(a.seconds, SCAN_MIN_S), SCAN_MAX_S)
    sys.stdout.write(json.dumps(scan(seconds, a.dev)) + "\n")


# The helper runs the supervisor's own image, so it never pulls.
BLE_HELPER_IMAGE = "jbrain2-supervisor:local"
BLE_HELPER_LABEL = "jbrain.blescan"


class BleScanBusyError(RuntimeError):
    """One radio, one scan: a second would fight the first over the scan settings."""


class BleScans:
    """Starts the scan helper and reads its one line back."""

    def __init__(self, client: docker.DockerClient) -> None:
        self._client = client
        self._lock = threading.Lock()

    def run(self, seconds: int) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            raise BleScanBusyError("a Bluetooth scan is already running")
        try:
            return self._run(seconds)
        finally:
            self._lock.release()

    def ring(
        self,
        address: str,
        address_type: str,
        auth_key: str,
        *,
        volume: str,
        seconds: int,
    ) -> dict[str, Any]:
        """Ring one Tile (`ble_ring`), under the same lock: a ring and a scan would
        fight over the one radio as two scans would."""
        if not self._lock.acquire(blocking=False):
            raise BleScanBusyError("the Bluetooth radio is busy")
        try:
            return self._helper(
                [
                    "supervisor.ble_ring",
                    "--address",
                    address,
                    "--address-type",
                    address_type,
                    "--volume",
                    volume,
                    "--seconds",
                    str(int(seconds)),
                ],
                # Two connects, the handshake and the song (`ble_ring`'s deadline,
                # seconds + 100, ends it first).
                timeout_s=seconds + 120,
                # The key goes in the environment, not the command line any host
                # process can read; the container is gone seconds later.
                environment={"JBRAIN_TILE_KEY": auth_key},
            )
        finally:
            self._lock.release()

    def _run(self, seconds: int) -> dict[str, Any]:
        return self._helper(
            ["supervisor.ble_scan", "--seconds", str(int(seconds))],
            timeout_s=seconds + 20,
        )

    def _helper(
        self,
        module_args: list[str],
        *,
        timeout_s: float,
        environment: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        from docker.types import LogConfig

        with contextlib.suppress(Exception):
            for stale in self._client.containers.list(
                all=True, filters={"label": BLE_HELPER_LABEL}
            ):
                stale.remove(force=True)
        container = self._client.containers.create(
            BLE_HELPER_IMAGE,
            command=["/app/.venv/bin/python", "-m", *module_args],
            name=f"jbrain-blescan-{time.time_ns()}",
            labels={**SELF_IMAGE_HELPER_LABELS, BLE_HELPER_LABEL: "1"},
            healthcheck=SELF_IMAGE_HELPER_HEALTHCHECK,
            environment=environment or {},
            network_mode="host",
            read_only=True,
            cap_drop=["ALL"],
            cap_add=["NET_RAW", "NET_ADMIN"],
            security_opt=["no-new-privileges"],
            mem_limit="128m",
            pids_limit=16,
            log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "1m"}),
        )
        try:
            container.start()
            try:
                container.wait(timeout=timeout_s)
            except Exception:
                with contextlib.suppress(Exception):
                    container.kill()
                return {
                    "ok": False,
                    "error": "the Bluetooth helper did not finish in time",
                }
            stdout = cast(bytes, container.logs(stdout=True, stderr=False))
            stderr = cast(bytes, container.logs(stdout=False, stderr=True))
        finally:
            with contextlib.suppress(Exception):
                container.remove(force=True)
        return parse_helper_output(stdout, stderr)


def parse_helper_output(stdout: bytes, stderr: bytes) -> dict[str, Any]:
    lines = stdout.decode("utf-8", errors="replace").strip().splitlines()
    if lines:
        with contextlib.suppress(ValueError):
            parsed = json.loads(lines[-1])
            if isinstance(parsed, dict):
                return cast(dict[str, Any], parsed)
    tail = stderr.decode("utf-8", errors="replace")[-800:]
    return {"ok": False, "error": "the scan helper printed no result", "stderr": tail}


if __name__ == "__main__":
    main()
