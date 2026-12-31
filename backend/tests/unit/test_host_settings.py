"""The host-settings check, and specifically that it catches the silence that cost a freeze.

`ttm.pages_limit` had been set to 124 GiB on a 121 GiB box by our own installer. That is not
a "slightly loose" value — at or above MemTotal the mechanism is INERT, because the
over-commit it exists to refuse can never occur. Nothing in the product said so, and it was
found weeks later by reading a shell script. These pin the check that makes it visible.
"""

from pathlib import Path

from jbrain.host_settings import check_host_settings, check_npu

_MEM_TOTAL_KB = 127_098_492  # ~121.2 GiB, this box
_PAGES_PER_GIB = 262_144


def _host(tmp_path: Path, *, pages_limit: int | None, **sysctls: int) -> tuple[Path, Path]:
    """A stand-in /proc and /sys. `pages_limit=None` omits the ttm module entirely."""
    proc, sys_path = tmp_path / "proc", tmp_path / "sys"
    (proc / "sys" / "vm").mkdir(parents=True, exist_ok=True)
    (proc / "meminfo").write_text(f"MemTotal:       {_MEM_TOTAL_KB} kB\n")
    for name, value in {
        "min_free_kbytes": 2097152,
        "watermark_scale_factor": 200,
        "swappiness": 10,
        **sysctls,
    }.items():
        (proc / "sys" / "vm" / name).write_text(f"{value}\n")
    if pages_limit is not None:
        params = sys_path / "module" / "ttm" / "parameters"
        params.mkdir(parents=True, exist_ok=True)
        (params / "pages_limit").write_text(f"{pages_limit}\n")
    else:
        sys_path.mkdir(parents=True, exist_ok=True)
    return proc, sys_path


def _by_key(tmp_path: Path, **kwargs: object) -> dict:
    proc, sys_path = _host(tmp_path, **kwargs)  # type: ignore[arg-type]
    return {c.key: c for c in check_host_settings(proc, sys_path)}


def test_a_limit_at_or_above_total_ram_reads_as_disabled(tmp_path: Path) -> None:
    """The exact live misconfiguration: 124 GiB on a 121 GiB box. It must not read as
    'high but fine' — the over-commit can never trip it, so the protection does not exist."""
    ttm = _by_key(tmp_path, pages_limit=124 * _PAGES_PER_GIB)["ttm.pages_limit"]
    assert ttm.ok is False
    assert "DISABLED" in ttm.impact
    assert ttm.needs_host is True, "grub + reboot — an Update cannot fix it"


def test_a_limit_below_total_ram_is_fine(tmp_path: Path) -> None:
    """MemTotal - 16 GiB, what the host script derives."""
    ttm = _by_key(tmp_path, pages_limit=105 * _PAGES_PER_GIB)["ttm.pages_limit"]
    assert ttm.ok is True and "105" in ttm.current


def test_a_limit_exactly_at_total_ram_is_still_disabled(tmp_path: Path) -> None:
    """The boundary is the whole point: equal to MemTotal is as inert as above it.

    Sized off MemTotal itself rather than the nearest whole GiB — 121 GiB is genuinely BELOW
    this box's 121.2 and would (correctly) pass, which is what the first version of this test
    asserted against."""
    exactly = _MEM_TOTAL_KB // 4  # kB -> 4 KiB pages
    assert _by_key(tmp_path, pages_limit=exactly)["ttm.pages_limit"].ok is False


def test_a_box_with_no_gpu_is_not_reported_as_broken(tmp_path: Path) -> None:
    """A cloud-only deploy has no ttm. Flagging that would train the owner to ignore this
    screen, which defeats the reason it exists."""
    ttm = _by_key(tmp_path, pages_limit=None)["ttm.pages_limit"]
    assert ttm.ok is True and "n/a" in ttm.current


def test_the_sysctls_are_checked_in_the_right_direction(tmp_path: Path) -> None:
    """min_free/watermark are floors, swappiness is a ceiling — inverting one would report a
    hardened box as broken and an unhardened one as fine."""
    good = _by_key(tmp_path, pages_limit=105 * _PAGES_PER_GIB)
    assert all(
        good[f"vm.{n}"].ok for n in ("min_free_kbytes", "watermark_scale_factor", "swappiness")
    )

    bad = _by_key(
        tmp_path,
        pages_limit=105 * _PAGES_PER_GIB,
        min_free_kbytes=67584,  # a stock Ubuntu box
        watermark_scale_factor=10,
        swappiness=60,
    )
    assert not any(
        bad[f"vm.{n}"].ok for n in ("min_free_kbytes", "watermark_scale_factor", "swappiness")
    )


def test_the_sysctls_do_not_claim_to_need_a_shell(tmp_path: Path) -> None:
    """They apply from an ordinary Update through the privileged one-shot, so the remedy is
    a button. Only the boot parameter is genuinely host-bound, and conflating the two would
    make the owner think nothing here is actionable."""
    checks = _by_key(tmp_path, pages_limit=105 * _PAGES_PER_GIB)
    assert checks["vm.swappiness"].needs_host is False
    assert "Update" in checks["vm.swappiness"].remedy


def test_failures_sort_first(tmp_path: Path) -> None:
    """A screen that shows one row must show the broken one."""
    proc, sys_path = _host(tmp_path, pages_limit=124 * _PAGES_PER_GIB)
    assert check_host_settings(proc, sys_path)[0].ok is False


def test_an_unreadable_host_reports_unknown_rather_than_healthy(tmp_path: Path) -> None:
    """Best-effort must not mean optimistic: a check that cannot read its input has to say
    so, or the screen quietly asserts a box is safe when nobody looked."""
    empty = tmp_path / "nothing"
    (empty / "sys").mkdir(parents=True)
    checks = {c.key: c for c in check_host_settings(empty, empty / "sys")}
    assert checks["vm.swappiness"].current == "unknown"
    assert checks["vm.swappiness"].ok is False


def _gpu_host(
    tmp_path: Path, *, osrelease: str, mes: str | None = "0x00000080", vram_gib: int = 2
) -> dict:
    tmp_path.mkdir(parents=True, exist_ok=True)
    proc, sys_path = _host(tmp_path, pages_limit=105 * _PAGES_PER_GIB)
    (proc / "sys" / "kernel").mkdir(parents=True)
    (proc / "sys" / "kernel" / "osrelease").write_text(osrelease + "\n")
    (sys_path / "class" / "kfd" / "kfd").mkdir(parents=True)
    device = sys_path / "class" / "drm" / "card1" / "device"
    (device / "fw_version").mkdir(parents=True)
    (device / "mem_info_vram_total").write_text(f"{vram_gib << 30}\n")
    if mes is not None:
        (device / "fw_version" / "mes_fw_version").write_text(mes + "\n")
    return {c.key: c for c in check_host_settings(proc, sys_path)}


def test_a_kernel_without_the_eviction_fixes_is_flagged(tmp_path: Path) -> None:
    """The box's last recorded kernel (6.18.35) predates the KFD eviction fixes that two ROCm
    processes need to share the GPU: it must not read as fine."""
    kernel = _gpu_host(tmp_path, osrelease="6.18.35-061835-generic")["kernel"]
    assert kernel.ok is False and kernel.needs_host is True
    assert "LACKS" in kernel.impact


def test_kernels_with_the_eviction_fixes_pass(tmp_path: Path) -> None:
    for release in (
        "6.18.68-061868-generic",
        "6.18.70+",
        "7.3.8-070308-generic",
        "7.4.0-rc3",
        "7.4.0-070400-generic",
    ):
        sub = tmp_path / release
        sub.mkdir()
        assert _gpu_host(sub, osrelease=release)["kernel"].ok, release


def test_kernels_between_the_fixed_lines_are_flagged(tmp_path: Path) -> None:
    """6.19 to 7.2 (Ubuntu's stock 7.0 among them) carry none of the backports."""
    for release in ("7.0.0-30-generic", "6.19.4", "7.3.7-070307-generic", "garbage"):
        sub = tmp_path / release
        sub.mkdir()
        assert not _gpu_host(sub, osrelease=release)["kernel"].ok, release


def test_the_pulled_mes_firmware_is_flagged(tmp_path: Path) -> None:
    bad = _gpu_host(tmp_path / "a", osrelease="6.18.68", mes="0x00000083")
    assert bad["gpu.mes_firmware"].ok is False
    good = _gpu_host(tmp_path / "b", osrelease="6.18.68", mes="0x00000092")
    assert good["gpu.mes_firmware"].ok is True
    # A kernel that does not expose the version gets no row rather than a false alarm.
    assert "gpu.mes_firmware" not in _gpu_host(tmp_path / "c", osrelease="6.18.68", mes=None)


def test_a_large_bios_carve_out_is_flagged(tmp_path: Path) -> None:
    big = _gpu_host(tmp_path / "a", osrelease="6.18.68", vram_gib=64)["gpu.bios_carve_out"]
    assert big.ok is False and big.needs_host is True and big.current == "64 GiB"
    assert _gpu_host(tmp_path / "b", osrelease="6.18.68", vram_gib=2)["gpu.bios_carve_out"].ok


def test_a_box_without_a_gpu_gets_no_gpu_rows(tmp_path: Path) -> None:
    keys = set(_by_key(tmp_path, pages_limit=None))
    assert not {"kernel", "gpu.mes_firmware", "gpu.bios_carve_out"} & keys


def test_ttm_without_kfd_gets_no_gpu_rows(tmp_path: Path) -> None:
    """ttm also loads for virtual GPUs (qxl, bochs): no KFD, no eviction-fix alarm."""
    keys = set(_by_key(tmp_path, pages_limit=105 * _PAGES_PER_GIB))
    assert "ttm.pages_limit" in keys and "kernel" not in keys


def test_renders_share_the_gpu_with_gufo_only_on_a_fixed_kernel(tmp_path: Path) -> None:
    from jbrain.host_settings import kernel_has_eviction_fixes

    for release, fixed in (("7.3.9-070309-generic", True), ("7.0.0-48-generic", False)):
        proc = tmp_path / release / "proc"
        (proc / "sys" / "kernel").mkdir(parents=True)
        (proc / "sys" / "kernel" / "osrelease").write_text(release + "\n")
        assert kernel_has_eviction_fixes(proc) is fixed, release
    assert kernel_has_eviction_fixes(tmp_path / "missing") is False


def _npu(
    sys_path: Path, *, driver: str | None, node: bool, loaded: bool = False, device: str = "0x17f0"
) -> None:
    dev = sys_path / "bus" / "pci" / "devices" / "0000:c6:00.1"
    dev.mkdir(parents=True)
    (dev / "vendor").write_text("0x1022\n")
    (dev / "device").write_text(f"{device}\n")
    if loaded or driver == "amdxdna":
        (sys_path / "module" / "amdxdna").mkdir(parents=True)
    if driver is not None:
        target = sys_path / "bus" / "pci" / "drivers" / driver
        target.mkdir(parents=True)
        (dev / "driver").symlink_to(target)
    if node:
        (dev / "accel" / "accel0").mkdir(parents=True)


def test_an_npu_with_no_driver_loaded_names_the_module(tmp_path: Path) -> None:
    """What the box showed: Gufo could not open the NPU. The row names why."""
    _npu(tmp_path, driver=None, node=False)
    npu = check_npu(tmp_path, tmp_path)
    assert npu is not None and npu.ok is False and npu.needs_host is True
    assert "no driver loaded" in npu.current and "modprobe amdxdna" in npu.remedy


def test_a_loaded_driver_that_never_bound_points_at_the_firmware(tmp_path: Path) -> None:
    """amdxdna starts the NPU before binding, so a failed start leaves it loaded and unbound."""
    _npu(tmp_path, driver=None, node=False, loaded=True)
    npu = check_npu(tmp_path, tmp_path)
    assert npu is not None and npu.ok is False
    assert "not bound" in npu.current and "firmware" in npu.remedy


def test_a_working_npu_passes_and_other_devices_get_no_row(tmp_path: Path) -> None:
    _npu(tmp_path / "a", driver="amdxdna", node=True)
    npu = check_npu(tmp_path / "a", tmp_path)
    assert npu is not None and npu.ok is True and npu.current.endswith("/dev/accel/accel0")
    # The laptop sensor hub shares the NPU's PCI class; it is not the NPU.
    _npu(tmp_path / "b", driver="amd_sfh", node=False, device="0x15e4")
    assert check_npu(tmp_path / "b", tmp_path) is None


def test_the_npu_is_not_one_of_ops_host_checks(tmp_path: Path) -> None:
    """The NPU serves only opt-in voices: Ops' host tile must not turn red for it."""
    proc, sys_path = _host(tmp_path, pages_limit=105 * _PAGES_PER_GIB)
    _npu(sys_path, driver=None, node=False)
    assert all(c.key != "npu" for c in check_host_settings(proc, sys_path))


def test_an_npu_on_a_kernel_booted_with_the_iommu_off_names_that(tmp_path: Path) -> None:
    """What the box's kernel log said: "aie2_init: Running without IOMMU not supported"."""
    _npu(tmp_path, driver=None, node=False, loaded=True)
    (tmp_path / "cmdline").write_text("BOOT_IMAGE=/vmlinuz ro amd_iommu=off ttm.pages_limit=1\n")
    npu = check_npu(tmp_path, tmp_path)
    assert npu is not None and npu.ok is False
    # The IOMMU stays off for prompt speed: nothing uses the NPU, so nothing is asked of the owner.
    assert "IOMMU is off" in npu.current and npu.remedy.startswith("Nothing to do")
    assert "iommu=pt" not in npu.remedy
    (tmp_path / "cmdline").write_text("BOOT_IMAGE=/vmlinuz ro iommu=pt\n")
    passthrough = check_npu(tmp_path, tmp_path)
    assert passthrough is not None and "not bound" in passthrough.current
