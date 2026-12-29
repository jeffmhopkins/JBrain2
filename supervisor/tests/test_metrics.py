"""Host metrics parsing and the /metrics route."""

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from supervisor import host_metrics
from supervisor.gateway import (
    COMPOSE_SERVICE_LABEL,
    ComposeDockerGateway,
    redact_command,
)
from tests.conftest import AUTH

MEMINFO = """MemTotal:        4030000 kB
MemFree:          512000 kB
MemAvailable:    1500000 kB
Buffers:           64000 kB
Cached:           800000 kB
SwapTotal:       2097152 kB
SwapFree:        2000000 kB
Shmem:            256000 kB
AnonPages:        900000 kB
Slab:             128000 kB
SReclaimable:      96000 kB
SUnreclaim:        32000 kB
Unevictable:       10000 kB
"""


def _drm_with_busy(root: Path, by_card: dict[str, str]) -> Path:
    """Build a fake /sys/class/drm tree: {card_name: gpu_busy_percent text}."""
    for card, value in by_card.items():
        device = root / card / "device"
        device.mkdir(parents=True)
        (device / "gpu_busy_percent").write_text(value)
    return root


def _drm_with_gpu_mem(root: Path, by_card: dict[str, dict[str, str]]) -> Path:
    """Build a fake /sys/class/drm tree: {card: {mem_info_leaf: text}}."""
    for card, files in by_card.items():
        device = root / card / "device"
        device.mkdir(parents=True)
        for name, text in files.items():
            (device / name).write_text(text)
    return root


def _hwmon_with_fans(root: Path, by_chip: dict[str, dict[str, str]]) -> Path:
    """Build a fake /sys/class/hwmon tree: {hwmonN: {filename: text}}.

    Filenames are the hwmon leaf names, e.g. "name", "fan1_input", "fan1_label".
    """
    for chip, files in by_chip.items():
        chip_dir = root / chip
        chip_dir.mkdir(parents=True)
        for name, text in files.items():
            (chip_dir / name).write_text(text)
    return root


def test_read_host_metrics_parses_proc(tmp_path: Path) -> None:
    (tmp_path / "meminfo").write_text(MEMINFO)
    (tmp_path / "loadavg").write_text("0.42 0.30 0.18 1/123 4567\n")
    (tmp_path / "uptime").write_text("86400.55 170000.00\n")
    drm = _drm_with_busy(tmp_path / "drm", {"card0": "37\n"})
    hwmon = _hwmon_with_fans(
        tmp_path / "hwmon",
        {
            "hwmon0": {
                "name": "amdgpu\n",
                "fan1_input": "2100\n",
                "power1_average": "14001000\n",
            }
        },
    )

    m = host_metrics.read_host_metrics(
        proc=tmp_path, disk_path="/", drm=drm, hwmon=hwmon
    )

    assert m.mem_total_bytes == 4030000 * 1024
    assert m.mem_available_bytes == 1500000 * 1024
    assert m.swap_total_bytes == 2097152 * 1024
    assert m.load_1m == 0.42
    assert m.load_15m == 0.18
    assert m.uptime_seconds == 86400
    assert m.disk_total_bytes > 0
    assert m.gpu_busy_percent == 37.0
    assert m.fan_rpm == {"amdgpu fan1": 2100}
    assert m.apu_power_w == 14.001
    # The curated breakdown carries the attribution fields present in meminfo (as
    # bytes) and omits ones that aren't there (no Mapped/Mlocked/KReclaimable line).
    assert m.mem_breakdown is not None
    assert m.mem_breakdown["Shmem"] == 256000 * 1024
    assert m.mem_breakdown["AnonPages"] == 900000 * 1024
    assert m.mem_breakdown["SUnreclaim"] == 32000 * 1024
    assert "Mapped" not in m.mem_breakdown
    # This fake DRM tree has no mem_info_* files, so GPU-memory telemetry is absent.
    assert m.gpu_mem is None


def test_read_amdgpu_mem_sums_across_cards_and_skips_malformed(tmp_path: Path) -> None:
    drm = _drm_with_gpu_mem(
        tmp_path,
        {
            "card0": {
                "mem_info_gtt_used": "10000",
                "mem_info_gtt_total": "90000",
                "mem_info_vram_used": "2000",
                "mem_info_vram_total": "8000",
            },
            # A second card exposing the same counters is summed in.
            "card1": {
                "mem_info_gtt_used": "5000",
                "mem_info_gtt_total": "90000",
                "mem_info_vram_used": "1000",
                "mem_info_vram_total": "8000",
            },
            # A card missing a field is skipped whole, never counted partially.
            "card2": {"mem_info_gtt_used": "999"},
        },
    )
    gpu = host_metrics.read_amdgpu_mem(drm)
    assert gpu is not None
    assert gpu.gtt_used_bytes == 15000
    assert gpu.gtt_total_bytes == 180000
    assert gpu.vram_used_bytes == 3000


def test_read_amdgpu_mem_is_none_without_counters(tmp_path: Path) -> None:
    # A DRM card with only gpu_busy (no mem_info_* files): None, never a zeroed
    # struct that would imply the iGPU holds nothing.
    _drm_with_busy(tmp_path, {"card0": "0\n"})
    assert host_metrics.read_amdgpu_mem(tmp_path) is None


# /proc/net/dev: two header rows (no ':', so skipped), then
# "iface: rx_bytes rx_packets ...(6 more)... tx_bytes tx_packets ...".
NET_DEV = """Inter-| Receive | Transmit
 face |bytes ... |bytes ...
    lo: 100 1 0 0 0 0 0 0 200 1 0 0 0 0 0 0
  eth0: 1000 10 0 0 0 0 0 0 2000 20 0 0 0 0 0 0
 wlan0: 500 5 0 0 0 0 0 0 700 7 0 0 0 0 0 0
docker0: 9 9 0 0 0 0 0 0 9 9 0 0 0 0 0 0
veth1a2b: 8 8 0 0 0 0 0 0 8 8 0 0 0 0 0 0
"""


def test_read_net_counters_sums_physical_only(tmp_path: Path) -> None:
    net_dev = tmp_path / "net" / "dev"
    net_dev.parent.mkdir()
    net_dev.write_text(NET_DEV)
    net = host_metrics.read_net_counters(net_dev)
    assert net is not None
    # eth0 + wlan0 (Wi-Fi) both counted; lo, docker0, veth* excluded.
    assert net.rx_bytes == 1500
    assert net.tx_bytes == 2700


def test_read_net_counters_is_none_without_procfile(tmp_path: Path) -> None:
    assert host_metrics.read_net_counters(tmp_path / "net" / "dev") is None


def test_read_host_metrics_prefers_host_net_dev_over_local(
    tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    # The container's own proc/net/dev sees only its veth; the host's (bind-mounted
    # and named by HOST_NET_DEV) carries the real Wi-Fi/ethernet uplink. The env
    # path must win so the counters aren't stuck on the container-internal number.
    (tmp_path / "meminfo").write_text(MEMINFO)
    (tmp_path / "loadavg").write_text("0.1 0.1 0.1 1/1 1\n")
    (tmp_path / "uptime").write_text("100.0 100.0\n")
    (tmp_path / "net").mkdir()
    (tmp_path / "net" / "dev").write_text(
        "  eth0: 1 0 0 0 0 0 0 0 2 0 0 0 0 0 0 0\n"  # container veth only
    )
    host_net = tmp_path / "host_net_dev"
    host_net.write_text(NET_DEV)  # host file: eth0 + wlan0
    monkeypatch.setenv("HOST_NET_DEV", str(host_net))

    m = host_metrics.read_host_metrics(proc=tmp_path, drm=tmp_path, hwmon=tmp_path)

    assert m.net is not None
    assert m.net.rx_bytes == 1500  # from the host file, not the container's eth0=1
    assert m.net.tx_bytes == 2700


# /proc/diskstats cols: major minor name reads merged sectors_read ... sectors_written
DISKSTATS = """ 259 0 nvme0n1 100 0 2048 50 200 0 4096 80 0 60 130
 259 1 nvme0n1p1 90 0 1024 40 180 0 2048 70 0 55 110
 7 0 loop0 5 0 40 2 0 0 0 0 0 1 2
 253 0 dm-0 300 0 8192 90 400 0 16384 120 0 90 210
   8 0 sda 10 0 512 5 20 0 1024 8 0 6 13
"""


def _sysblock(root: Path, names: list[str]) -> Path:
    for name in names:
        (root / name).mkdir(parents=True)
    return root


def test_read_disk_counters_sums_whole_disks_and_skips_partitions_and_virtual(
    tmp_path: Path,
) -> None:
    (tmp_path / "diskstats").write_text(DISKSTATS)
    # Whole disks are top-level /sys/block entries; the partition and dm/loop are
    # present in diskstats but must be excluded (partition not in /sys/block top
    # level; dm-/loop by prefix) so I/O isn't double-counted.
    sysblock = _sysblock(tmp_path / "block", ["nvme0n1", "dm-0", "loop0", "sda"])
    disk = host_metrics.read_disk_counters(tmp_path, sysblock)
    assert disk is not None
    # nvme0n1 (2048r/4096w sectors) + sda (512r/1024w), x512; p1/dm-0/loop0 out.
    assert disk.read_bytes == (2048 + 512) * 512
    assert disk.write_bytes == (4096 + 1024) * 512


def test_read_disk_counters_is_none_without_procfile(tmp_path: Path) -> None:
    assert host_metrics.read_disk_counters(tmp_path, tmp_path / "block") is None


def test_read_apu_power_prefers_average_over_input(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path,
        {
            "hwmon0": {"name": "k10temp\n"},  # a non-amdgpu chip is skipped
            "hwmon1": {
                "name": "amdgpu\n",
                "power1_average": "14001000\n",
                "power1_input": "9000000\n",
            },
        },
    )
    # µW -> W, from the amdgpu chip, preferring the smoothed average.
    assert host_metrics.read_apu_power_w(hwmon) == 14.001


def test_read_apu_power_falls_back_to_input(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path, {"hwmon0": {"name": "amdgpu\n", "power1_input": "5500000\n"}}
    )
    assert host_metrics.read_apu_power_w(hwmon) == 5.5


def test_read_apu_power_is_none_without_amdgpu(tmp_path: Path) -> None:
    # No amdgpu power attribute (non-AMD / no /sys): None, never a fake 0.
    _hwmon_with_fans(tmp_path, {"hwmon0": {"name": "k10temp\n"}})
    assert host_metrics.read_apu_power_w(tmp_path) is None


def test_read_fan_rpm_prefers_label_and_keeps_zero(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path,
        {
            "hwmon0": {
                "name": "k10temp\n",
                "fan1_input": "0\n",
                "fan1_label": "CPU Fan\n",
            },
            "hwmon1": {"name": "amdgpu\n", "fan1_input": "1850\n"},
        },
    )
    # A labeled fan uses its label; an unlabeled one falls back to chip + index.
    # A 0 reading is a stopped fan, not absent telemetry, so it is kept.
    assert host_metrics.read_fan_rpm(hwmon) == {"CPU Fan": 0, "amdgpu fan1": 1850}


def test_read_fan_rpm_disambiguates_duplicate_labels(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path,
        {
            "hwmon0": {"name": "ec\n", "fan1_input": "1200\n", "fan1_label": "Fan\n"},
            "hwmon1": {"name": "ec\n", "fan1_input": "1300\n", "fan1_label": "Fan\n"},
        },
    )
    assert host_metrics.read_fan_rpm(hwmon) == {"Fan": 1200, "Fan (2)": 1300}


def test_read_fan_rpm_is_none_without_telemetry(tmp_path: Path) -> None:
    # No hwmon fan inputs (a VM / fanless box / no /sys): None, never an empty dict.
    assert host_metrics.read_fan_rpm(tmp_path) is None


def test_read_temps_takes_gpu_edge_and_the_hottest_core_die(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path,
        {
            # A drive's sensor is not one Ops shows.
            "hwmon0": {"name": "nvme\n", "temp1_input": "41850\n"},
            "hwmon1": {
                "name": "amdgpu\n",
                "temp1_input": "52000\n",
                "temp1_label": "edge\n",
            },
            "hwmon2": {
                "name": "k10temp\n",
                "temp1_input": "61250\n",
                "temp1_label": "Tctl\n",
                "temp3_input": "55000\n",
                "temp3_label": "Tccd1\n",
                "temp4_input": "57400\n",
                "temp4_label": "Tccd2\n",
            },
        },
    )
    assert host_metrics.read_temps_c(hwmon) == {
        "GPU": 52.0,
        "CPU": 57.4,
        "CPU Tctl": 61.2,
    }


def test_cpu_falls_back_to_tdie_and_keeps_tctl_apart(tmp_path: Path) -> None:
    # Tctl read a steady 98 °C (the chip's limit) at idle on the box: not a die.
    tdie = _hwmon_with_fans(
        tmp_path / "a",
        {
            "hwmon0": {
                "name": "k10temp\n",
                "temp1_input": "98000\n",
                "temp1_label": "Tctl\n",
                "temp2_input": "44000\n",
                "temp2_label": "Tdie\n",
            }
        },
    )
    assert host_metrics.read_temps_c(tdie) == {"CPU": 44.0, "CPU Tctl": 98.0}
    tctl_only = _hwmon_with_fans(
        tmp_path / "b",
        {
            "hwmon0": {
                "name": "k10temp\n",
                "temp1_input": "98000\n",
                "temp1_label": "Tctl\n",
            }
        },
    )
    # Recorded, never as "CPU", so Ops shows no CPU heat it cannot trust.
    assert host_metrics.read_temps_c(tctl_only) == {"CPU Tctl": 98.0}


def test_gpu_falls_back_to_the_first_unlabeled_sensor(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path, {"hwmon0": {"name": "amdgpu\n", "temp1_input": "48000\n"}}
    )
    assert host_metrics.read_temps_c(hwmon) == {"GPU": 48.0}


def test_sensor_dump_lists_every_chip_and_zone(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path / "h",
        {
            "hwmon1": {
                "name": "k10temp\n",
                "temp1_input": "98000\n",
                "temp1_label": "Tctl\n",
                "temp1_crit": "100000\n",
            },
            "hwmon0": {"name": "nvme\n", "temp1_input": "41850\n"},
        },
    )
    zone = tmp_path / "t" / "thermal_zone0"
    zone.mkdir(parents=True)
    (zone / "type").write_text("acpitz\n")
    (zone / "temp").write_text("53000\n")
    dump = host_metrics.read_sensor_dump(hwmon, tmp_path / "t")
    assert dump["chips"] == [
        {
            "hwmon": "hwmon0",
            "name": "nvme",
            "temps": [
                {"label": "temp1", "input_c": 41.9, "max_c": None, "crit_c": None}
            ],
        },
        {
            "hwmon": "hwmon1",
            "name": "k10temp",
            "temps": [
                {"label": "Tctl", "input_c": 98.0, "max_c": None, "crit_c": 100.0}
            ],
        },
    ]
    assert dump["thermal_zones"] == [
        {"zone": "thermal_zone0", "type": "acpitz", "temp_c": 53.0}
    ]
    assert host_metrics.read_sensor_dump(tmp_path / "x", tmp_path / "y") == {
        "chips": [],
        "thermal_zones": [],
    }


def test_read_temps_drops_a_sensor_that_is_not_ready(tmp_path: Path) -> None:
    hwmon = _hwmon_with_fans(
        tmp_path,
        {
            "hwmon0": {"name": "amdgpu\n", "temp1_input": "0\n"},
            "hwmon1": {"name": "k10temp\n", "temp1_input": "garbage\n"},
        },
    )
    assert host_metrics.read_temps_c(hwmon) is None


def test_read_temps_is_none_without_sensors(tmp_path: Path) -> None:
    assert host_metrics.read_temps_c(tmp_path) is None


def test_read_gpu_busy_takes_the_busiest_card(tmp_path: Path) -> None:
    drm = _drm_with_busy(tmp_path, {"card0": "12\n", "card1": "88\n"})
    assert host_metrics.read_gpu_busy_percent(drm) == 88.0


def test_read_gpu_busy_is_none_without_telemetry(tmp_path: Path) -> None:
    # No amdgpu attribute (non-AMD box / /sys not exposed): None, never a fake 0.
    assert host_metrics.read_gpu_busy_percent(tmp_path) is None


def _stat(user: int, idle: int, iowait: int = 0, threads: int = 4) -> str:
    # cpu user nice system idle iowait irq softirq steal guest guest_nice
    head = f"cpu  {user} 0 0 {idle} {iowait} 0 0 0 0 0\n"
    rows = "".join(f"cpu{i} 1 0 0 1 0 0 0 0 0 0\n" for i in range(threads))
    return head + rows + "intr 1 2 3\nctxt 99\n"


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_cpu_busy_waits_once_then_measures_since_the_last_reading(
    tmp_path: Path,
) -> None:
    # 32 threads, 300 of the next 1000 jiffies busy, 100 waiting on IO (not busy).
    stat = tmp_path / "stat"
    stat.write_text(_stat(1000, 9000, 0, threads=32))
    clock = _Clock()
    waited: list[float] = []

    after_wait = [
        _stat(1300, 9600, 100, threads=32),
        _stat(2300, 10600, 100, threads=32),
    ]

    def tick(s: float) -> None:
        waited.append(s)
        clock.t += s
        stat.write_text(after_wait.pop(0))

    cpu = host_metrics.CpuBusy(sleep=tick, clock=clock)
    assert cpu.read(tmp_path) == (30.0, 32)
    assert waited == [0.25]
    # A second later: measured against the last reading, with no wait.
    clock.t += 1.0
    stat.write_text(_stat(2300, 9600, 100, threads=32))
    assert cpu.read(tmp_path) == (100.0, 32)
    assert waited == [0.25]
    # Right on top of it: the same answer, not a meaningless sliver.
    clock.t += 0.05
    assert cpu.read(tmp_path) == (100.0, 32)
    # Long idle since: stale, so it waits for a fresh window again (all idle in it).
    clock.t += 120.0
    assert cpu.read(tmp_path) == (0.0, 32)
    assert waited == [0.25, 0.25]


def test_cpu_busy_is_none_without_a_readable_stat(tmp_path: Path) -> None:
    def cpu() -> host_metrics.CpuBusy:
        return host_metrics.CpuBusy(sleep=lambda _s: None, clock=_Clock())

    assert cpu().read(tmp_path) == (None, None)
    (tmp_path / "stat").write_text("intr 1 2\n")
    assert cpu().read(tmp_path) == (None, None)
    # No jiffies passed between the reads: no percentage, but the thread count stands.
    (tmp_path / "stat").write_text(_stat(5, 5, threads=8))
    assert cpu().read(tmp_path) == (None, 8)


def test_metrics_route(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(
        host_metrics,
        "read_host_metrics",
        lambda: host_metrics.HostMetrics(
            mem_total_bytes=4 << 30,
            mem_available_bytes=1 << 30,
            swap_total_bytes=0,
            swap_free_bytes=0,
            disk_total_bytes=40 << 30,
            disk_free_bytes=25 << 30,
            load_1m=0.5,
            load_5m=0.4,
            load_15m=0.3,
            uptime_seconds=12345,
            gpu_busy_percent=42.0,
            cpu_busy_percent=31.5,
            cpu_threads=32,
            fan_rpm={"CPU Fan": 2100},
            apu_power_w=14.0,
            temps_c={"GPU": 51.0, "CPU": 58.5},
            gpu_mem=host_metrics.GpuMem(
                gtt_used_bytes=12 << 30,
                gtt_total_bytes=100 << 30,
                vram_used_bytes=1 << 30,
                vram_total_bytes=4 << 30,
            ),
            mem_breakdown={"Shmem": 256 << 20, "AnonPages": 900 << 20},
            net=host_metrics.NetCounters(rx_bytes=5_000_000, tx_bytes=3_000_000),
            disk_io=host_metrics.DiskCounters(
                read_bytes=9_000_000, write_bytes=7_000_000
            ),
        ),
    )
    assert client.get("/metrics").status_code == 401

    body = client.get("/metrics", headers=AUTH).json()
    assert body["mem_total_bytes"] == 4 << 30
    assert body["disk_free_bytes"] == 25 << 30
    assert body["gpu_busy_percent"] == 42.0
    assert body["cpu_busy_percent"] == 31.5 and body["cpu_threads"] == 32
    assert body["fan_rpm"] == {"CPU Fan": 2100}
    assert body["apu_power_w"] == 14.0
    assert body["temps_c"] == {"GPU": 51.0, "CPU": 58.5}
    assert body["gpu_mem"]["gtt_used_bytes"] == 12 << 30
    assert body["gpu_mem"]["vram_total_bytes"] == 4 << 30
    assert body["mem_breakdown"]["Shmem"] == 256 << 20
    assert body["net"]["rx_bytes"] == 5_000_000
    assert body["disk_io"]["write_bytes"] == 7_000_000
    # The 5 s history sampler skips the per-container stats, the slow part.
    assert body["containers"] is not None
    lean = client.get("/metrics?containers=false", headers=AUTH).json()
    assert lean["containers"] is None and lean["gpu_busy_percent"] == 42.0
    assert body["containers"]
    assert body["containers"][0]["mem_bytes"] == 100 << 20


def test_processes_route(client: TestClient) -> None:
    assert client.get("/processes").status_code == 401

    body = client.get("/processes", headers=AUTH).json()
    assert body["processes"]
    first = body["processes"][0]
    assert first["rss_bytes"] == 50 << 20
    assert first["pid"] == 1000
    assert "--serve" in first["command"]


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("cloudflared run --token s3cr3t", "cloudflared run --token [hidden]"),
        ("x --token -s3cr3t --port 80", "x --token [hidden] --port 80"),
        ("x --api-key=s3cr3t --port 80", "x --api-key=[hidden] --port 80"),
        ("env TUNNEL_TOKEN=s3cr3t x", "env TUNNEL_TOKEN=[hidden] x"),
        ("curl -H X-Api-Key: s3cr3t u", "curl -H X-Api-Key: [hidden] u"),
        ('x {"password":"s3cr3t","a":1}', 'x {"password":"[hidden]","a":1}'),
        ("x Authorization: Bearer s3cr3t -v", "x Authorization: [hidden] -v"),
        ("curl -u me:s3cr3t u", "curl -u me:[hidden] u"),
        ("curl -ume:s3cr3t u", "curl -ume:[hidden] u"),
        ("curl --cookie a=s3cr3t u", "curl --cookie [hidden] u"),
        ("x -H X-Auth: Bearer s3cr3tabc", "x -H X-Auth: Bearer [hidden]"),
        ("env MASTER_KEY=s3cr3t x", "env MASTER_KEY=[hidden] x"),
        ("env DBPASS=s3cr3t x", "env DBPASS=[hidden] x"),
        ("redis --requirepass s3cr3t", "redis --requirepass [hidden]"),
        ("env PGPASSWORD=s3cr3t psql", "env PGPASSWORD=[hidden] psql"),
        ("x authToken=s3cr3t&b=1", "x authToken=[hidden]&b=1"),
        ("x hf_s3cr3ts3cr3ts3cr3t", "x hf_[hidden]"),
        ("ffmpeg -i rtsp://me:s3@cr3t@cam/1", "ffmpeg -i rtsp://[hidden]@cam/1"),
        ("get http://cam/?user=me&password=s3cr3t&ch=1", None),
        ("x eyJhbGciOiJzM2NyM3QifQ.s3cr3t", "x [hidden]"),
    ],
)
def test_secrets_on_a_command_line_are_hidden(command: str, shown: str | None) -> None:
    out = redact_command(command)
    assert "s3cr3t" not in out and "cr3t@" not in out
    if shown is not None:
        assert out == shown
    else:
        assert out.endswith("?user=me&password=[hidden]&ch=1")


@pytest.mark.parametrize(
    "command",
    [
        "gufo serve llm --shared-state-tokens 2097152 --kv-type q8_fit",
        "chrome --password-store=basic --use-mock-keychain",
        "docker run -u 1000:1000 alpine",
        "llama-server -m /models/x.gguf -b 2048 -ub 512",
        "python3 -u main.py --listen 0.0.0.0:8188",
        "x --bypass 4 compass=north",
        "uvicorn jbrain.main:app --host 0.0.0.0 --port 8000",
        "postgres: jbrain_app jbrain 172.21.0.10(34760) idle",
        "ffmpeg -i http://camaudio:1984/api/stream.mp4?src=cam_1",
    ],
)
def test_an_ordinary_command_line_is_left_alone(command: str) -> None:
    assert redact_command(command) == command


@pytest.mark.parametrize(
    "unit",
    ["-", "-a", "-token", "a", "token ", "x://", "-u=", "/-u=", "--user=", "-u ", " "],
)
def test_a_hostile_command_line_does_not_stall_the_supervisor(unit: str) -> None:
    long = unit * (120_000 // len(unit))
    start = time.monotonic()
    redact_command(long)
    # Quadratic took minutes at this size, holding the GIL; linear is well under 1 s.
    assert time.monotonic() - start < 5


def test_the_process_list_is_redacted_at_its_source() -> None:
    container = SimpleNamespace(
        labels={COMPOSE_SERVICE_LABEL: "cloudflared"},
        top=lambda ps_args: {
            "Titles": ["PID", "RSS", "COMMAND"],
            "Processes": [["7", "10", "cloudflared run --token s3cr3t"]],
        },
    )
    client = SimpleNamespace(
        containers=SimpleNamespace(list=lambda filters: [container])
    )

    gateway = ComposeDockerGateway(cast(Any, client), "jbrain", "/opt/jbrain2")
    assert [p.command for p in gateway.container_processes()] == [
        "cloudflared run --token [hidden]"
    ]


def test_sensors_route_needs_the_token(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    dump = {"chips": [{"hwmon": "hwmon0", "name": "k10temp", "temps": []}]}
    monkeypatch.setattr(host_metrics, "read_sensor_dump", lambda: dump)
    assert client.get("/sensors").status_code == 401
    assert client.get("/sensors", headers=AUTH).json() == dump
