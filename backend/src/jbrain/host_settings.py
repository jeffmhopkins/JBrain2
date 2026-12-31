"""Host settings the app depends on but cannot apply, checked and surfaced.

Some of this box's protection lives in the kernel command line and in sysctls. The app reads
them, relies on them, and — for the boot parameters — has no way to change them: they need
`/etc/default/grub` and a reboot. That is a real terminal dependency, and CLAUDE.md #10 says
a terminal dependency is a gap to design out. Where it cannot be removed, the next best thing
is to stop it being SILENT.

It was silent, and it cost a power cycle. `ttm.pages_limit` was set to 124 GiB on a 121 GiB
box by our own installer, which disables it: the limit exists to turn a GTT over-commit into
a clean -ENOSPC before the pages are handed out, and above MemTotal that condition never
trips. Nothing in the product said so. The owner found out because a freeze was investigated
three weeks later and someone read the script.

So this module answers "is the host actually configured the way the app assumes", and the
Ops screen shows it. Read-only, best-effort, and honest: a value it cannot read reports as
unknown rather than as fine.

Everything here comes from /proc and /sys, which Docker maps from the host and does not
namespace for these paths, so the api container reads the HOST's real values — the same
arrangement `host_metrics` already relies on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# Pages are 4 KiB; ttm counts its limit in pages.
_KIB_PER_PAGE = 4
_KIB_PER_GIB = 1024 * 1024

# What the host script reserves for everything that is not the GPU
# (scripts/strix-halo-host-setup.sh derives ttm.pages_limit as MemTotal minus this).
HOST_RESERVE_GIB = 16


@dataclass(frozen=True)
class HostSetting:
    """One checked setting. `ok=False` means the app's assumption does not hold."""

    key: str
    current: str
    expected: str
    ok: bool
    # What breaks when it is wrong — the reason this is worth a row on a screen.
    impact: str
    # What the owner has to do. Named honestly, including when it needs the host.
    remedy: str
    # True when applying it needs a shell the owner does not have. These are the ones worth
    # surfacing loudest, because no amount of updating will fix them.
    needs_host: bool = False


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _mem_total_gib(proc: Path) -> float | None:
    text = _read(proc / "meminfo")
    if not text:
        return None
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) / _KIB_PER_GIB
    return None


def _ttm_pages_limit(sys_path: Path, mem_total_gib: float | None) -> HostSetting:
    """The GTT over-commit ceiling — the setting whose silence cost a power cycle.

    Checked against MemTotal rather than against a target: any value at or above it is
    inert, and that is the failure that matters. A value merely higher than we would choose
    is worth noting; a value that disables the mechanism is worth shouting about."""
    module = sys_path / "module" / "ttm"
    # Only meaningful where ttm is loaded. A box with local hosting off may have no GPU and no ttm,
    # and reporting that as a failure would train the owner to ignore this screen — which is the
    # opposite of why it exists.
    if not module.exists():
        return HostSetting(
            key="ttm.pages_limit",
            current="n/a — no ttm module",
            expected="n/a",
            ok=True,
            impact="No GPU driver on this box, so there is no GTT to bound.",
            remedy="",
        )
    headroom = (
        f" (we set {mem_total_gib - HOST_RESERVE_GIB:.0f})"
        if mem_total_gib and mem_total_gib > HOST_RESERVE_GIB
        else ""
    )
    expected = (
        f"< {mem_total_gib:.0f} GiB{headroom}"
        if mem_total_gib
        else f"MemTotal less {HOST_RESERVE_GIB} GiB"
    )
    raw = _read(module / "parameters" / "pages_limit")
    if raw is None or not raw.isdigit():
        return HostSetting(
            key="ttm.pages_limit",
            current="unknown",
            expected=expected,
            ok=False,
            impact="Cannot tell whether GTT over-commit is bounded.",
            remedy="The ttm module is loaded but its parameter is unreadable.",
            needs_host=True,
        )
    limit_gib = int(raw) * _KIB_PER_PAGE / _KIB_PER_GIB
    inert = mem_total_gib is not None and limit_gib >= mem_total_gib
    return HostSetting(
        key="ttm.pages_limit",
        current=f"{limit_gib:.0f} GiB",
        expected=expected,
        ok=not inert,
        impact=(
            "DISABLED — the limit is at or above total RAM, so a GTT over-commit cannot be "
            "refused and becomes a reclaim livelock instead of a clean error. This is the "
            "2026-08-19 freeze."
            if inert
            else "Bounds GTT so an over-commit fails cleanly instead of livelocking."
        ),
        remedy=(
            "Edit ttm.pages_limit in /etc/default/grub, run update-grub, reboot. An Update "
            "corrects it for the CURRENT boot where the kernel allows it, but only grub "
            "makes it survive one."
        ),
        needs_host=True,
    )


# The first releases of each line with all three KFD eviction fixes (MES TLB flush after
# eviction, concurrent-eviction quiesce, TLB fence handling). On an older kernel, host
# compaction evicting a ROCm process's queues can let the GPU touch freed pages; two ROCm
# processes beside each other (Gufo and ComfyUI) hard-hung the box on 2026-12-18.
_EVICTION_FIXED = {(6, 18): 68, (7, 3): 8}
_EVICTION_FIXED_FROM = (7, 4)
# linux-firmware 20251125's MES, which AMD pulled ("will not work with any kernel").
_BAD_MES = 0x83
# The BIOS UMA carve-out should be the smallest offered (2 GiB); GTT serves the GPU the rest.
_VRAM_CARVE_OUT_MAX_GIB = 4


def _kernel_version(raw: str) -> tuple[int, int, int] | None:
    # Leading digits only: "6.18.68-061868-generic", "6.18.68+", "6.12.43+deb13-amd64".
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", raw)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def _kernel(proc: Path) -> HostSetting:
    raw = _read(proc / "sys" / "kernel" / "osrelease") or "unknown"
    version = _kernel_version(raw)
    if version is None:
        ok = False
    elif version[:2] in _EVICTION_FIXED:
        ok = version[2] >= _EVICTION_FIXED[version[:2]]
    else:
        ok = version[:2] >= _EVICTION_FIXED_FROM
    return HostSetting(
        key="kernel",
        current=raw,
        expected="6.18.68+, 7.3.8+ or 7.4+",
        ok=ok,
        impact=(
            "Has the GPU queue-eviction fixes two ROCm processes need to share the GPU."
            if ok
            else "LACKS the GPU queue-eviction fixes: a render beside Gufo can hang the whole "
            "box (2026-12-18). Renders stay paused while Gufo serves."
        ),
        # By version alone: a distro kernel that backported the fixes still reads as lacking.
        remedy="Install a fixed mainline kernel and reboot (a one-time host step).",
        needs_host=True,
    )


def _amdgpu_devices(sys_path: Path) -> list[Path]:
    return sorted(
        d.parent for d in (sys_path / "class" / "drm").glob("card*/device/mem_info_vram_total")
    )


def _mes_firmware(device: Path) -> HostSetting | None:
    raw = _read(device / "fw_version" / "mes_fw_version")
    if raw is None:
        return None
    try:
        value = int(raw, 16)
    except ValueError:
        value = None
    return HostSetting(
        key="gpu.mes_firmware",
        current=raw,
        expected=f"not {_BAD_MES:#x}",
        ok=value is not None and value != _BAD_MES,
        impact=(
            "The GPU scheduler firmware AMD pulled: page faults and evicted queues."
            if value == _BAD_MES
            else "The GPU scheduler firmware that evicts and restores queues."
        ),
        remedy="Update linux-firmware past 20251125 and reboot (a host step).",
        needs_host=True,
    )


def _vram_carve_out(device: Path) -> HostSetting | None:
    raw = _read(device / "mem_info_vram_total")
    if raw is None or not raw.isdigit():
        return None
    gib = int(raw) / (1 << 30)
    ok = gib <= _VRAM_CARVE_OUT_MAX_GIB
    return HostSetting(
        key="gpu.bios_carve_out",
        current=f"{gib:.0f} GiB",
        expected=f"<= {_VRAM_CARVE_OUT_MAX_GIB} GiB (the BIOS's smallest UMA size)",
        ok=ok,
        impact=(
            "A fixed BIOS split this large leaves the rest of RAM to the host and was behind a "
            "Gufo device_lost on Strix Halo (gufo#2108)."
            if not ok
            else "GPU memory comes from GTT, sized by ttm.pages_limit."
        ),
        remedy="In the BIOS, set UMA Frame Buffer Size to the smallest (2G); see "
        "STRIX_HALO_SETUP Phase 0.",
        needs_host=True,
    )


# The XDNA NPU on the PCI bus, by AMD's device ids (Phoenix/Hawk Point, Strix/Strix Halo): its
# class, "signal processing controller", is shared with the laptop sensor hub.
_AMD = "0x1022"
_NPU_IDS = ("0x1502", "0x17f0")


def _npu_devices(sys_path: Path) -> list[Path]:
    devices = sys_path / "bus" / "pci" / "devices"
    return sorted(
        d
        for d in devices.glob("*")
        if _read(d / "vendor") == _AMD and _read(d / "device") in _NPU_IDS
    )


def _iommu_off(proc: Path) -> bool:
    """Whether the kernel was booted with the IOMMU off. amdxdna refuses to start without one
    ("Running without IOMMU not supported"), and scripts/strix-halo-host-setup.sh sets
    `amd_iommu=off` for a few percent of prompt speed, so on this box that is the usual cause."""
    words = (_read(proc / "cmdline") or "").split()
    return "amd_iommu=off" in words or "iommu=off" in words


def check_npu(sys_path: Path = Path("/sys"), proc: Path = Path("/proc")) -> HostSetting | None:
    """Whether the NPU the NPU voices need is usable. None where the box has no NPU at all.

    Each step names the next one missing, since every one is a host step: the device on the bus,
    the amdxdna driver bound to it, then the /dev/accel node the driver makes once its firmware
    loads, which is what Gufo opens ("cannot open the NPU: No such device" when it is absent)."""
    found = _npu_devices(sys_path)
    if not found:
        return None
    device = found[0]
    driver_link = device / "driver"
    driver = driver_link.resolve().name if driver_link.exists() else None
    nodes = sorted(p.name for p in (device / "accel").glob("accel*"))
    loaded = (sys_path / "module" / "amdxdna").exists()
    ok = driver == "amdxdna" and bool(nodes)
    if ok:
        current, remedy = f"{device.name}: amdxdna, /dev/accel/{nodes[0]}", "Nothing to do."
    elif _iommu_off(proc):
        current, remedy = (
            f"{device.name}: the IOMMU is off (amd_iommu=off), which amdxdna will not run without",
            "Trade-off: the IOMMU off makes the chat model's prompt processing about 5-12% "
            "faster. To use the NPU, replace amd_iommu=off with iommu=pt in /etc/default/grub, "
            "run update-grub and reboot; strix-halo-host-setup.sh sets it off again if re-run.",
        )
    elif driver is None and not loaded:
        current, remedy = (
            f"{device.name}: no driver loaded",
            "Load the amdxdna module (`modprobe amdxdna`, and list it in /etc/modules-load.d) "
            "on a kernel built with it (6.14+), then reboot or run Ops → Update.",
        )
    elif driver is None:
        # amdxdna starts the NPU before it binds, so a loaded module with nothing bound is a
        # probe that failed, nearly always its firmware.
        current, remedy = (
            f"{device.name}: amdxdna loaded but not bound (its start failed)",
            "Update linux-firmware for the amdnpu firmware and reboot; the kernel log names "
            "the failure.",
        )
    else:
        current, remedy = (
            f"{device.name}: {driver} bound, no /dev/accel node",
            "Bind the NPU to amdxdna, with its firmware from linux-firmware, and reboot.",
        )
    return HostSetting(
        key="npu",
        current=current,
        expected="amdxdna bound, /dev/accel/accel0",
        ok=ok,
        impact=(
            "The NPU voices (Qwen3 on the XDNA NPU) can run."
            if ok
            else "The NPU voices cannot run; read-aloud speaks them with Kokoro instead."
        ),
        remedy=remedy,
        needs_host=not ok,
    )


def _sysctl(proc: Path, name: str, want: int, *, at_least: bool, impact: str) -> HostSetting:
    raw = _read(proc / "sys" / "vm" / name)
    ok = raw is not None and raw.isdigit() and (int(raw) >= want if at_least else int(raw) <= want)
    return HostSetting(
        key=f"vm.{name}",
        current=raw or "unknown",
        expected=f"{'>=' if at_least else '<='} {want}",
        ok=ok,
        impact=impact,
        # These DO apply from an ordinary Update (update-inner.sh writes them through a
        # privileged one-shot), so the remedy is a button rather than a shell.
        remedy="Ops -> Update applies this; deploy/oom-hardening.sh makes it survive a reboot.",
    )


def kernel_has_eviction_fixes(proc: Path = Path("/proc")) -> bool:
    """Whether the running kernel carries the GPU queue-eviction fixes, the condition for
    ComfyUI to share the GPU with Gufo. An unreadable or unparsable version reads as no."""
    return _kernel(proc).ok


def check_host_settings(
    proc: Path = Path("/proc"), sys_path: Path = Path("/sys")
) -> list[HostSetting]:
    """Every host setting the app assumes, with whether it currently holds.

    Ordered worst-first so a screen showing only the top row shows the one that matters."""
    mem_total_gib = _mem_total_gib(proc)
    checks = [
        _ttm_pages_limit(sys_path, mem_total_gib),
        _sysctl(
            proc,
            "min_free_kbytes",
            2097152,
            at_least=True,
            impact="Reclaim starts earlier, so the killer gets CPU before a livelock.",
        ),
        _sysctl(
            proc,
            "watermark_scale_factor",
            200,
            at_least=True,
            impact="Widens the gap reclaim works in, so it thrashes less under pressure.",
        ),
        _sysctl(
            proc,
            "swappiness",
            10,
            at_least=False,
            impact="Keeps the box out of swap, where every service ran for seven hours.",
        ),
    ]
    # The GPU rows only where KFD runs: ttm alone also loads for virtual GPUs (qxl, bochs) and
    # other vendors, where an eviction-fix alarm would be false and train the owner to ignore
    # this screen.
    if (sys_path / "class" / "kfd" / "kfd").exists():
        checks.append(_kernel(proc))
        for device in _amdgpu_devices(sys_path)[:1]:
            checks.extend(c for c in (_mes_firmware(device), _vram_carve_out(device)) if c)
    return sorted(checks, key=lambda c: (c.ok, not c.needs_host))
