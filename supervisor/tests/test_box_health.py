from __future__ import annotations

from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from supervisor import box_health, host_metrics

from .conftest import AUTH

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"

# A boot's ring buffer as syslog(2) returns it: priority, seconds since boot, text.
LOG = "\n".join(
    [
        "<6>[    0.000000] Linux version 7.3.9-070309-generic",
        "<4>[ 3600.100000] amdgpu 0000:c5:00.0: amdgpu: ring gfx_0.0.0 timeout",
        "<3>[ 3601.200000] amdgpu 0000:c5:00.0: amdgpu: GPU reset begin!",
        "<6>[ 5000.000000] usb 3-1: new high-speed USB device",
        "<3>[ 7000.000000] Out of memory: Killed process 4242 (python3) total-vm:9GB",
        "<6>[ 7100.000000] amdgpu: [drm] UVD and UVD ENC initialized successfully.",
    ]
)


def _proc(tmp_path: Path, uptime: str = "10800.0 1.0", psi: str | None = None) -> Path:
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "uptime").write_text(uptime)
    if psi is not None:
        (proc / "pressure").mkdir()
        (proc / "pressure" / "memory").write_text(psi)
    return proc


def _empty(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.mkdir()
    return path


def test_kernel_log_faults_become_findings_with_their_evidence(tmp_path: Path) -> None:
    health = box_health.check(
        read_log=lambda: LOG,
        proc=_proc(tmp_path),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    assert health.log_read and health.log_reaches_s == 0.0
    by_id = {f.id: f for f in health.findings}
    # Routine driver lines (the UVD one says "amdgpu") match nothing.
    assert set(by_id) == {"gpu.reset", "memory.oom_killer"}
    reset = by_id["gpu.reset"]
    assert reset.severity == "critical"
    # The timeout and the reset a second later are one incident, counted once.
    assert reset.title == "The GPU hung or was reset"
    assert reset.evidence[0].startswith("1 h ago: amdgpu")
    assert by_id["memory.oom_killer"].evidence == [
        "1 h ago: Out of memory: Killed process 4242 (python3) total-vm:9GB"
    ]


def test_evidence_keeps_the_newest_lines(tmp_path: Path) -> None:
    log = "\n".join(
        f"<3>[ {i * 60}.000000] amdgpu: [gfxhub] page fault (src_id:0) at 0x{i}"
        for i in range(9)
    )
    health = box_health.check(
        read_log=lambda: log,
        proc=_proc(tmp_path),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    (fault,) = health.findings
    assert fault.id == "gpu.page_fault" and fault.title.endswith("(9 times)")
    assert len(fault.evidence) == 5 and fault.evidence[-1].endswith("0x8")


def test_an_unreadable_log_says_so_and_still_checks_the_sensors(tmp_path: Path) -> None:
    hwmon = tmp_path / "hwmon"
    (hwmon / "hwmon0").mkdir(parents=True)
    (hwmon / "hwmon0" / "name").write_text("amdgpu\n")
    (hwmon / "hwmon0" / "temp1_input").write_text("96000\n")
    health = box_health.check(
        read_log=lambda: None,
        proc=_proc(tmp_path),
        drm=_empty(tmp_path, "drm"),
        hwmon=hwmon,
    )
    assert not health.log_read and health.log_reaches_s is None
    (hot,) = health.findings
    assert hot.id == "thermal.gpu" and hot.severity == "warning"
    assert hot.title == "The GPU is at 96 °C"


def test_sensor_rules_fire_only_past_their_lines() -> None:
    gib = 1 << 30
    quiet = box_health.sensor_findings(
        temps_c={"GPU": 70.0, "CPU": 94.4},
        gpu_busy=95.0,
        sclk_mhz=2900,
        psi_avg10=2.0,
        gpu_mem=host_metrics.GpuMem(50 * gib, 100 * gib, 0, 2 * gib),
    )
    assert quiet == []
    loud = box_health.sensor_findings(
        temps_c={"CPU": 96.0},
        gpu_busy=97.0,
        sclk_mhz=800,
        psi_avg10=55.0,
        gpu_mem=host_metrics.GpuMem(99 * gib, 100 * gib, 0, 2 * gib),
    )
    by_id = {f.id: f.severity for f in loud}
    assert by_id == {
        "thermal.cpu": "warning",
        "power.gpu_clock_stuck": "note",
        "memory.pressure": "critical",
        "memory.gtt_pressure": "warning",
    }


def test_an_idle_gpu_at_a_low_clock_is_fine() -> None:
    assert box_health.sensor_findings(None, 3.0, 600, None, None) == []


def test_critical_findings_come_first(tmp_path: Path) -> None:
    log = "<3>[ 10.000000] amdgpu: [gfxhub] page fault (src_id:0)\n" + (
        "<3>[ 20.000000] Out of memory: Killed process 9 (gufo)"
    )
    health = box_health.check(
        read_log=lambda: log,
        proc=_proc(tmp_path),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    assert [f.severity for f in health.findings] == ["critical", "warning"]


def test_reads_the_current_shader_clock_and_memory_pressure(tmp_path: Path) -> None:
    device = tmp_path / "drm" / "card1" / "device"
    device.mkdir(parents=True)
    (device / "pp_dpm_sclk").write_text("0: 600Mhz\n1: 1100Mhz *\n2: 2900Mhz\n")
    assert box_health.read_sclk_mhz(tmp_path / "drm") == 1100
    assert box_health.read_sclk_mhz(tmp_path / "nothing") is None
    proc = _proc(
        tmp_path,
        psi="some avg10=12.50 avg60=3.00 avg300=1.00 total=1\n"
        "full avg10=4.00 avg60=1.00 avg300=0.00 total=1\n",
    )
    assert box_health.read_psi_some_avg10(proc) == 12.5
    assert box_health.read_psi_some_avg10(tmp_path / "nothing") is None


def test_ago_reads_in_minutes_hours_and_days() -> None:
    assert box_health._ago(100.0, 400.0) == "5 min ago"
    assert box_health._ago(0.0, 7200.0) == "2 h ago"
    assert box_health._ago(0.0, 200000.0) == "2 d ago"
    assert box_health._ago(500.0, 400.0) == "0 min ago"


def test_lines_without_a_timestamp_are_ignored() -> None:
    assert box_health._parse_log("garbage\n<6>[  1.5] ok\n") == [(1.5, "ok")]


def test_route_needs_the_token_and_returns_the_findings(
    client: TestClient, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(
        box_health,
        "check",
        lambda: box_health.BoxHealth(
            findings=[
                box_health.Finding(
                    "gpu.reset", "critical", "The GPU hung", "Run Ops → Update.", ["x"]
                )
            ],
            log_read=True,
            log_reaches_s=12.0,
        ),
    )
    assert client.get("/box-health").status_code == 401
    body = client.get("/box-health", headers=AUTH).json()
    assert body == {
        "findings": [
            {
                "id": "gpu.reset",
                "severity": "critical",
                "title": "The GPU hung",
                "advice": "Run Ops → Update.",
                "evidence": ["x"],
            }
        ],
        "log_read": True,
        "log_reaches_s": 12.0,
    }


def test_the_supervisor_may_read_the_kernel_log() -> None:
    compose = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
    assert compose["services"]["supervisor"]["cap_add"] == ["SYSLOG"]


def test_syslog_read_is_none_without_the_capability_or_returns_text() -> None:
    # Either outcome is honest; what it must never do is raise.
    text = box_health._syslog_read_all()
    assert text is None or isinstance(text, str)


def _buddy(tmp_path: Path, small: int, huge: int) -> Path:
    # Order 0 is 4 KiB, order 9 is 2 MiB: `small` order-0 pages, `huge` order-9 blocks.
    proc = tmp_path / "proc"
    proc.mkdir(exist_ok=True)
    zeros = " ".join(["0"] * 8)
    (proc / "buddyinfo").write_text(
        "Node 0, zone      DMA      1 0 0 0 0 0 0 0 0 0 0\n"
        f"Node 0, zone   Normal {small} {zeros} {huge} 0\n"
    )
    return proc


def _hist(
    *samples: tuple[float, float, float, dict[int, int]],
) -> box_health.FragHistory:
    h = box_health.FragHistory()
    for at, free, huge, ev in samples:
        h.record(box_health.MemSample(at, free, huge, ev))
    return h


def test_reads_the_split_of_free_memory(tmp_path: Path) -> None:
    # 40 GiB free in 4 KiB pages, 0.4 GiB in 2 MiB blocks: the box on 2026-12-29.
    split = box_health.read_free_gib(_buddy(tmp_path, 40 * 262144, 205))
    assert split is not None
    assert round(split[1], 1) == 0.4
    assert box_health.read_free_gib(tmp_path / "missing") is None


def test_scattered_memory_without_gpu_pauses_is_only_a_note() -> None:
    h = _hist((0, 44, 0.4, {7: 9000}), (3600, 44, 0.4, {7: 11_000}))
    found = box_health.fragmentation_finding(h)
    assert found is not None
    assert (found.severity, "no action needed" in found.title) == ("note", True)
    assert "paused 2 s in the last hour" in found.evidence[-1]


def test_scattered_memory_that_pauses_the_gpu_needs_action() -> None:
    h = _hist((0, 44, 0.4, {7: 9000}), (3600, 44, 0.4, {7: 50_000}))
    found = box_health.fragmentation_finding(h)
    assert found is not None
    assert (found.severity, "needs action" in found.title) == ("warning", True)


def test_a_restarted_model_does_not_count_as_a_pause() -> None:
    # pid 7 went away and pid 8 is new: neither has a baseline, so nothing paused.
    h = _hist((0, 44, 0.4, {7: 90_000}), (3600, 44, 0.4, {8: 60_000}))
    found = box_health.fragmentation_finding(h)
    assert found is not None and found.severity == "note"


def test_no_baseline_yet_or_unscattered_memory() -> None:
    fresh = box_health.fragmentation_finding(_hist((0, 44, 0.4, {7: 99_000})))
    assert fresh is not None and fresh.severity == "note"
    assert "half an hour of readings first" in fresh.advice
    assert box_health.fragmentation_finding(_hist((0, 44, 30.0, {}))) is None
    assert box_health.fragmentation_finding(_hist((0, 4, 0.1, {}))) is None
    assert box_health.fragmentation_finding(box_health.FragHistory()) is None


def test_reads_gpu_eviction_time_per_process(tmp_path: Path) -> None:
    proc = tmp_path / "class" / "kfd" / "kfd" / "proc"
    for pid, ms in ((7, "120"), (8, "5")):
        stats = proc / str(pid) / "stats_1234"
        stats.mkdir(parents=True)
        (stats / "evicted_ms").write_text(ms)
    assert box_health.read_kfd_evicted_ms(tmp_path) == {7: 120, 8: 5}
    assert box_health.read_kfd_evicted_ms(tmp_path / "none") == {}


def test_a_service_at_its_own_cap_is_not_the_box_running_out(tmp_path: Path) -> None:
    log = "\n".join(
        [
            "<3>[ 100.0] oom-kill:constraint=CONSTRAINT_MEMCG,task_memcg=/docker/ab",
            "<3>[ 100.1] Memory cgroup out of memory: Killed process 77 (demucs)",
        ]
    )
    health = box_health.check(
        read_log=lambda: log,
        proc=_proc(tmp_path),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    (limit,) = health.findings
    assert (limit.id, limit.severity) == ("memory.service_limit", "warning")
    assert limit.title == "A service hit its own memory cap"


def test_an_old_log_finding_stays_visible_but_stops_counting(tmp_path: Path) -> None:
    log = "<3>[ 100.0] amdgpu 0000:c5:00.0: amdgpu: GPU reset begin!"
    health = box_health.check(
        read_log=lambda: log,
        proc=_proc(tmp_path, uptime=f"{3 * 86400}.0 1.0"),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    (old,) = health.findings
    assert old.severity == "note"
    assert old.title == "The GPU hung or was reset, last 2 d ago"
    assert old.advice.startswith("From earlier this boot")


def test_kernel_addresses_are_scrubbed_from_evidence() -> None:
    lines = [(10.0, "amdgpu: [gfxhub] page fault at address 0x00007f3a9c2e1000")]
    (fault,) = box_health.log_findings(lines, 20.0)
    assert fault.evidence == ["0 min ago: amdgpu: [gfxhub] page fault at address 0x…"]


def test_amdgpu_throttling_counts_as_a_thermal_event() -> None:
    lines = [
        (5.0, "amdgpu 0000:c5:00.0: GPU is throttled, expect performance decrease")
    ]
    assert [f.id for f in box_health.log_findings(lines, 10.0)] == ["thermal.kernel"]


def test_no_gpu_programs_means_no_pause_figure() -> None:
    h = _hist((0, 44, 0.4, {}), (3600, 44, 0.4, {}))
    found = box_health.fragmentation_finding(h)
    assert found is not None and found.severity == "note"
    assert found.evidence[-1] == "no GPU programs ran through the last hour"


def test_a_fault_repeating_for_an_hour_counts_as_many() -> None:
    lines = [(i * 5.0, "amdgpu: [gfxhub] page fault (src_id:0)") for i in range(720)]
    (fault,) = box_health.log_findings(lines, 3600.0)
    assert fault.title == "The GPU reported a page fault (240 times)"


def test_a_model_started_mid_hour_is_measured_from_its_first_reading() -> None:
    h = _hist(
        (0, 44, 0.4, {}), (1800, 44, 0.4, {77: 10_000}), (3600, 44, 0.4, {77: 55_000})
    )
    found = box_health.fragmentation_finding(h)
    assert found is not None and found.severity == "warning"
    assert "paused 45 s" in found.evidence[-1]


def test_a_model_seen_only_once_gives_no_pause_figure() -> None:
    h = _hist((0, 44, 0.4, {}), (3600, 44, 0.4, {77: 90_000}))
    found = box_health.fragmentation_finding(h)
    assert found is not None and found.severity == "note"
    assert found.evidence[-1] == "no GPU programs ran through the last hour"
    assert "readings first" not in found.advice


def test_the_allocating_task_oom_kill_is_a_box_oom() -> None:
    lines = [(1.0, "Out of memory (oom_kill_allocating_task): Killed process 5 (x)")]
    assert [f.id for f in box_health.log_findings(lines, 2.0)] == ["memory.oom_killer"]


def test_heat_is_judged_on_the_rounded_figure() -> None:
    (hot,) = box_health.sensor_findings({"CPU": 94.6}, None, None, None, None)
    assert hot.severity == "warning"


def test_tctl_is_never_judged_as_heat() -> None:
    assert box_health.sensor_findings({"CPU Tctl": 98.0}, None, None, None, None) == []


def test_a_failed_npu_start_is_a_note_with_the_drivers_reason(tmp_path: Path) -> None:
    log = "\n".join(
        [
            "<6>[    5.100000] amdxdna 0000:c7:00.1: enabling device (0000 -> 0002)",
            "<3>[    5.200000] amdxdna 0000:c7:00.1: [drm] *ERROR* aie2_init: "
            "request_firmware failed, ret -2",
            "<4>[    5.210000] amdxdna 0000:c7:00.1: probe with driver amdxdna failed",
        ]
    )
    health = box_health.check(
        read_log=lambda: log,
        proc=_proc(tmp_path),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    (npu,) = health.findings
    assert npu.id == "npu.start_failed" and npu.severity == "note"
    # The routine "enabling device" line is not evidence; both failure lines are.
    assert len(npu.evidence) == 2 and "ret -2" in npu.evidence[0]


def test_a_failed_npu_start_keeps_its_advice_all_boot(tmp_path: Path) -> None:
    # Only a reboot retries the probe, so a day-old line still asks for the fix.
    log = "<4>[    5.2] amdxdna 0000:c7:00.1: probe with driver amdxdna failed, ret -22"
    health = box_health.check(
        read_log=lambda: log,
        proc=_proc(tmp_path, uptime="300000.0 1.0"),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    (npu,) = health.findings
    assert npu.title == "The NPU driver could not start"
    assert "firmware" in npu.advice


def test_a_running_npus_chatter_is_not_a_failed_start(tmp_path: Path) -> None:
    log = "\n".join(
        [
            "<4>[    1.0] amdxdna: module verification failed: signature missing",
            "<6>[    5.1] amdxdna 0000:c7:00.1: fw version 1.5.4-382",
            "<3>[ 900.0] amdxdna 0000:c7:00.1: aie2_sched_job_timedout: Job timed out",
        ]
    )
    health = box_health.check(
        read_log=lambda: log,
        proc=_proc(tmp_path),
        drm=_empty(tmp_path, "drm"),
        hwmon=_empty(tmp_path, "hwmon"),
    )
    assert health.findings == []
