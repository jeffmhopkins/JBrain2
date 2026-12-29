"""The Bluetooth scan helper: advert parsing, the privacy fold, the /ble/scan route."""

from __future__ import annotations

import json
import socket
import struct
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from supervisor import ble_scan
from supervisor.app import create_app
from supervisor.ble_scan import BleScanBusyError, BleScans, Tally
from supervisor.config import Settings
from tests.conftest import AUTH, TOKEN, FakeGateway

TILE_AD = bytes([0x02, 0x01, 0x06, 0x03, 0x03, 0xED, 0xFE]) + bytes(
    [0x0D, 0x16, 0xED, 0xFE, 0x02, 0x00, 0x50, 0x34, 0x27, 0x0C, 0x28, 0x59, 0xAF, 0x20]
)
PHONE_AD = bytes([0x02, 0x01, 0x1A, 0x06, 0x09]) + b"Pixel"
ADDR = bytes([0xE2, 0x1E, 0xB5, 0x8C, 0x0D, 0x06])


def _legacy_report(addr: bytes, data: bytes, rssi: int) -> bytes:
    return (
        bytes([ble_scan.LE_ADV_REPORT, 1, 0x00, 0x01])
        + addr
        + bytes([len(data)])
        + data
        + struct.pack("<b", rssi)
    )


def _ext_report(addr: bytes, data: bytes, rssi: int) -> bytes:
    head = struct.pack("<HB", 0x0013, 0x01) + addr
    head += bytes([1, 0, 0xFF]) + struct.pack("<bb", 127, rssi)
    head += struct.pack("<H", 0) + bytes([0]) + bytes(6) + bytes([len(data)])
    return bytes([ble_scan.LE_EXT_ADV_REPORT, 1]) + head + data


def test_tile_service_data_is_found_in_an_advert() -> None:
    ad = ble_scan.parse_ad(TILE_AD)
    assert 0xFEED in ad["uuids"]
    assert ad["service_data"][0xFEED].hex() == "02005034270c2859af20"


def test_a_truncated_field_ends_the_walk_without_raising() -> None:
    ad = ble_scan.parse_ad(bytes([0x09, 0x09, 0x41]))
    assert ad == {"uuids": set(), "service_data": {}, "name": None}


@pytest.mark.parametrize("build", [_legacy_report, _ext_report])
def test_both_report_shapes_give_address_rssi_and_data(build: Any) -> None:
    out = ble_scan.parse_le_meta(build(ADDR, TILE_AD, -61))
    assert out == [("06:0D:8C:B5:1E:E2", -61, TILE_AD)]


def test_a_cut_report_is_dropped_not_guessed() -> None:
    assert ble_scan.parse_le_meta(_legacy_report(ADDR, TILE_AD, -61)[:-3]) == []
    assert ble_scan.parse_le_meta(_ext_report(ADDR, TILE_AD, -61)[:20]) == []
    assert ble_scan.parse_le_meta(b"") == []
    assert ble_scan.parse_le_meta(bytes([0x7F, 1, 2])) == []


def test_other_devices_are_counted_but_never_named() -> None:
    tally = Tally()
    tally.add("06:0D:8C:B5:1E:E2", -70, TILE_AD, 0.4)
    tally.add("06:0D:8C:B5:1E:E2", -58, TILE_AD, 2.4)
    tally.add("06:0D:8C:B5:1E:E2", 127, TILE_AD, 3.0)
    tally.add("AA:BB:CC:DD:EE:FF", -40, PHONE_AD, 1.0)

    out = tally.report()

    assert out["adverts"] == 4
    assert out["devices"] == 2
    assert out["other_devices"] == 1
    assert "AA:BB:CC:DD:EE:FF" not in json.dumps(out)
    assert "Pixel" not in json.dumps(out)
    (tile,) = out["tiles"]
    assert tile["rssi_max"] == -58
    assert tile["heard"] == 2  # the "not available" reading is not a sample
    assert tile["first_s"] == 0.4 and tile["last_s"] == 3.0
    assert tile["service_data"] == {"feed": "02005034270c2859af20"}


def test_adapters_report_an_rfkill_block(tmp_path: Path) -> None:
    (tmp_path / "class/bluetooth/hci0").mkdir(parents=True)
    (tmp_path / "class/bluetooth/hci0:3").mkdir(parents=True)
    rf = tmp_path / "class/rfkill/rfkill1"
    rf.mkdir(parents=True)
    for key, value in {
        "type": "bluetooth",
        "soft": "1",
        "hard": "0",
        "name": "hci0",
    }.items():
        (rf / key).write_text(value + "\n")

    assert ble_scan.adapters(tmp_path) == [{"name": "hci0", "rfkill_blocked": True}]


def test_helper_output_reads_the_last_json_line_or_says_why_not() -> None:
    assert ble_scan.parse_helper_output(b'noise\n{"ok": true}\n', b"") == {"ok": True}
    bad = ble_scan.parse_helper_output(b"", b"Traceback: boom")
    assert bad["ok"] is False and "boom" in bad["stderr"]


def test_main_clamps_the_length_and_prints_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[float] = []
    monkeypatch.setattr(ble_scan, "scan", lambda s, _d: seen.append(s) or {"ok": True})
    ble_scan.main(["--seconds", "999"])
    assert seen == [ble_scan.SCAN_MAX_S]
    assert json.loads(capsys.readouterr().out) == {"ok": True}


class _Container:
    def __init__(self, out: bytes, hang: bool = False) -> None:
        self.out, self.hang, self.removed, self.killed = out, hang, False, False

    def start(self) -> None: ...

    def wait(self, timeout: float) -> dict[str, int]:
        if self.hang:
            raise TimeoutError(timeout)
        return {"StatusCode": 0}

    def kill(self) -> None:
        self.killed = True

    def logs(self, stdout: bool, stderr: bool) -> bytes:
        return self.out if stdout else b""

    def remove(self, force: bool) -> None:
        self.removed = force


class _Containers:
    def __init__(self, container: _Container) -> None:
        self.container = container
        self.kwargs: dict[str, Any] = {}

    def list(self, **_kw: Any) -> list[_Container]:
        return []

    def create(self, image: str, **kwargs: Any) -> _Container:
        self.kwargs = {"image": image, **kwargs}
        return self.container


class _Client:
    def __init__(self, container: _Container) -> None:
        self.containers = _Containers(container)


def test_the_helper_gets_host_networking_and_only_the_radio_caps() -> None:
    fake = _Client(_Container(b'{"ok": true, "tiles": []}\n'))
    out = BleScans(fake).run(10)  # pyright: ignore[reportArgumentType]

    kw = fake.containers.kwargs
    assert out == {"ok": True, "tiles": []}
    assert kw["network_mode"] == "host"
    assert kw["cap_drop"] == ["ALL"]
    assert sorted(kw["cap_add"]) == ["NET_ADMIN", "NET_RAW"]
    assert kw["read_only"] is True
    assert kw["command"][-2:] == ["--seconds", "10"]
    assert fake.containers.container.removed
    # Run from the supervisor's own image: its inherited compose labels are blanked so
    # Ops never lists the scan as a second supervisor.
    assert kw["labels"]["com.docker.compose.service"] == ""
    assert kw["healthcheck"] == {"test": ["NONE"]}


def test_a_hung_helper_is_killed_and_removed() -> None:
    fake = _Client(_Container(b"", hang=True))
    out = BleScans(fake).run(5)  # pyright: ignore[reportArgumentType]
    assert out["ok"] is False
    assert fake.containers.container.killed and fake.containers.container.removed


class _FakeScans(BleScans):
    def __init__(self, result: dict[str, Any] | Exception) -> None:
        self.result = result
        self.asked: list[int] = []

    def run(self, seconds: int) -> dict[str, Any]:
        self.asked.append(seconds)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _client(gateway: FakeGateway, ble: BleScans | None) -> TestClient:
    app = create_app(
        Settings(supervisor_token=TOKEN), gateway, watch_api=False, ble=ble
    )
    return TestClient(app)


def test_route_runs_a_scan(gateway: FakeGateway) -> None:
    scans = _FakeScans({"ok": True, "tiles": []})
    with _client(gateway, scans) as c:
        resp = c.post("/ble/scan", json={"seconds": 20}, headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "tiles": []}
    assert scans.asked == [20]


def test_route_refuses_a_second_scan_and_a_long_one(gateway: FakeGateway) -> None:
    with _client(gateway, _FakeScans(BleScanBusyError("busy"))) as c:
        assert c.post("/ble/scan", json={}, headers=AUTH).status_code == 409
        assert (
            c.post("/ble/scan", json={"seconds": 600}, headers=AUTH).status_code == 422
        )
        assert c.post("/ble/scan", json={}).status_code == 401


def test_route_without_a_scanner_is_503(gateway: FakeGateway) -> None:
    with _client(gateway, None) as c:
        assert c.post("/ble/scan", json={}, headers=AUTH).status_code == 503


def test_one_scan_at_a_time() -> None:
    scans = BleScans(_Client(_Container(b"{}")))  # pyright: ignore[reportArgumentType]
    assert scans._lock.acquire()
    with pytest.raises(BleScanBusyError):
        scans.run(5)


class _FakeHci:
    """A socketpair stands in for the HCI socket, so select and recv are real."""

    def __init__(self, packets: list[bytes], fail: bool = False) -> None:
        self.sock, self.peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        for pkt in packets:
            self.peer.send(pkt)
        self.pending: list[bytes] = []
        self.fail = fail
        self.closed = False

    def command(self, _ocf: int, _params: bytes, timeout_s: float = 2.0) -> int:
        if self.fail:
            raise OSError(100, "Network is down")
        return 0

    def close(self) -> None:
        self.closed = True
        self.sock.close()
        self.peer.close()


def test_a_scan_folds_what_the_socket_hears(monkeypatch: pytest.MonkeyPatch) -> None:
    event = bytes([ble_scan.HCI_EVENT_PKT, ble_scan.EVT_LE_META, 0])
    fake = _FakeHci([event + _legacy_report(ADDR, TILE_AD, -55)])
    fake.pending.append(_legacy_report(bytes(6), PHONE_AD, -40))
    monkeypatch.setattr(ble_scan, "_Hci", lambda _d: fake)
    monkeypatch.setattr(ble_scan, "adapters", lambda: [])

    out = ble_scan.scan(0.3)

    assert out["ok"] is True and out["mode"] == "legacy"
    assert out["other_devices"] == 1
    assert out["tiles"][0]["rssi_max"] == -55
    assert fake.closed


def test_a_downed_radio_still_reports_its_adapters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeHci([], fail=True)
    monkeypatch.setattr(ble_scan, "_Hci", lambda _d: fake)
    blocked = [{"name": "hci0", "rfkill_blocked": True}]
    monkeypatch.setattr(ble_scan, "adapters", lambda: blocked)

    out = ble_scan.scan(1)

    assert out["ok"] is False
    assert "stopped answering" in out["error"]
    assert out["adapters"] == blocked
    assert fake.closed


def test_a_socket_that_will_not_open_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_d: int) -> None:
        raise OSError(97, "Address family not supported by protocol")

    monkeypatch.setattr(ble_scan, "_Hci", refuse)
    monkeypatch.setattr(ble_scan, "adapters", lambda: [])
    out = ble_scan.scan(1)
    assert out["ok"] is False and "host network namespace" in out["error"]
