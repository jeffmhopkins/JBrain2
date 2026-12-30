"""A read-only health check of the box: what this boot's kernel log and the
GPU say.

The owner runs the box without a terminal, so a fault the kernel logged (a GPU reset,
an OOM kill, a thermal warning) used to be found only by someone with a shell reading
`dmesg` after the fact. This turns those signals into a short list of findings with
their evidence, for Ops and the debug API. The rule set is adapted from
strixhalo-doctor (github.com/jwmoss/strixhalo-doctor, MIT), keeping the rules that
apply to a single Strix Halo box running containers; the host settings it also checks
are already `jbrain.host_settings`.

Nothing here changes anything. The kernel log is read through syslog(2), which needs
CAP_SYSLOG (granted to this container in compose) but no device or helper container:
the kernel's ring buffer is not namespaced, so this reads the host's. The ring buffer
holds the most recent messages only, so on a box up for weeks the earliest of this
boot may be gone; the response says how far back it reaches.
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.util
import functools
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from supervisor import host_metrics

# syslog(2) actions (linux/kernel/printk/printk.c).
_SYSLOG_ACTION_READ_ALL = 3
_SYSLOG_ACTION_SIZE_BUFFER = 10

# Evidence lines kept per finding: enough to see the pattern, short enough for a phone.
_EVIDENCE_MAX = 5
_LINE_MAX = 240
# One incident writes several matching lines within a second or two (a ring timeout,
# then the reset, then its result), so hits this close together count once.
_EVENT_GAP_S = 10.0
# A log finding whose newest hit is older than this is history, not a live problem: it
# stays visible as a note but stops counting as an issue, since only a reboot clears
# the log and the app has no reboot.
_LOG_STALE_S = 86400.0
# Long hex runs are kernel or GPU addresses: no use to the owner, and they leave the
# box through the debug API.
_HEX_ADDR = re.compile(r"0x[0-9a-fA-F]{12,}")

# The chip temperature lines, in °C: the firmware throttles near 95-100, and a lower
# line would turn the tile red on a long build's routine heat. Tctl is never judged
# (host_metrics keeps it as "CPU Tctl"): on this chip it reads the limit at idle.
TEMP_WARN_C = 95.0
TEMP_CRITICAL_C = 100.0

# A busy GPU whose shader clock sits at or below this is stuck in a low power state.
_SCLK_STUCK_MHZ = 1000
_BUSY_FOR_CLOCK = 90.0

# Memory PSI `some avg10`: the percent of the last 10 s some task stalled on memory.
# Above this the box is reclaiming hard enough to feel; its freezes started this way.
_PSI_WARN = 10.0
_PSI_CRITICAL = 40.0
# GTT use as a share of its limit: past this the next model load or render is refused.
_GTT_WARN = 0.95
# Free memory mostly in pieces under 2 MiB: every large GPU allocation then waits on
# compaction, and compaction evicts the GPU queues of the resident model. Only judged
# when enough is free that the split, not a shortage, is the problem.
_FRAG_MIN_FREE_GIB = 8.0
_FRAG_HUGE_SHARE = 0.10
_HUGE_ORDER = 9


@dataclass(frozen=True)
class Finding:
    id: str
    # "critical", "warning", or "note": a note is worth knowing but asks for nothing,
    # so the Host tile does not count it as an issue.
    severity: str
    title: str
    # What it means for the box, and what to try, in the owner's words.
    advice: str
    evidence: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class BoxHealth:
    findings: list[Finding]
    # Whether the kernel log could be read at all; False means its rules did not run.
    log_read: bool
    # Seconds since boot of the oldest message still in the ring buffer, or None.
    log_reaches_s: float | None


@dataclass(frozen=True)
class _LogRule:
    id: str
    severity: str
    title: str
    advice: str
    pattern: re.Pattern[str]
    # A fault only a reboot clears (a driver whose one start at boot failed) keeps its
    # advice however old its line is: "nothing to do" would be false.
    lasts_the_boot: bool = False


# Matched against the message text, case-insensitively. Kept narrow on purpose: a health
# check that cries wolf on routine driver chatter stops being read.
_LOG_RULES: tuple[_LogRule, ...] = (
    _LogRule(
        id="memory.oom_killer",
        severity="critical",
        title="The kernel killed a process for memory",
        advice=(
            "The box ran out of memory and the kernel chose a process to kill. "
            "Ops → Memory shows what holds memory now; a model or render that does "
            "not fit is the usual cause."
        ),
        # Case-sensitive: the whole-box kill reads "Out of memory: Killed process";
        # a service at its own cap reads "Memory cgroup out of memory: ...", below.
        pattern=re.compile(r"(?<!cgroup )Out of memory(?: \([^)]*\))?: Killed process"),
    ),
    _LogRule(
        id="memory.service_limit",
        severity="warning",
        title="A service hit its own memory cap",
        advice=(
            "One service used all the memory it is allowed and the kernel stopped a "
            "process inside it. The box itself was not short; the line below names "
            "the process. Docker restarts the service on its own."
        ),
        pattern=re.compile(r"Memory cgroup out of memory: Killed process"),
    ),
    _LogRule(
        id="gpu.reset",
        severity="critical",
        title="The GPU hung or was reset",
        advice=(
            "The GPU stopped answering. If the local model or images misbehave, "
            "restart gufo (and comfyui) from Ops → Services. If it hangs again, "
            "power-cycle the box: the app cannot restart the machine yet."
        ),
        pattern=re.compile(
            r"amdgpu.*(ring \S+ timeout|GPU reset begin|gpu recover|GPU hang|"
            r"MES failed|failed to (halt|suspend|resume))",
            re.IGNORECASE,
        ),
    ),
    _LogRule(
        id="gpu.page_fault",
        severity="warning",
        title="The GPU reported a page fault",
        advice=(
            "A GPU program read memory it did not own. One fault during a crash is "
            "expected; repeated ones point at an engine bug or the GPU firmware."
        ),
        pattern=re.compile(r"amdgpu.*page fault", re.IGNORECASE),
    ),
    _LogRule(
        id="gpu.memory_alloc",
        severity="warning",
        title="A GPU memory allocation failed",
        advice=(
            "The GPU asked for memory and was refused. The GTT limit did its job, but "
            "something tried to load more than fits beside what is resident."
        ),
        pattern=re.compile(
            r"(ttm|amdgpu).*(failed to allocate|out of memory|-ENOMEM|-ENOSPC)",
            re.IGNORECASE,
        ),
    ),
    _LogRule(
        id="thermal.kernel",
        severity="warning",
        title="The kernel logged a thermal event",
        advice=(
            "The chip got hot enough for the kernel to note it. Check that the box's "
            "vents are clear; Ops vitals show the temperatures now."
        ),
        pattern=re.compile(
            r"thermal.*(critical|shutdown|throttl)|temperature above threshold|"
            r"amdgpu.*throttled",
            re.IGNORECASE,
        ),
    ),
    _LogRule(
        id="npu.start_failed",
        # Only the NPU voices need it, and they fall back to Kokoro: worth reading,
        # never a reason to turn the Host tile red.
        severity="note",
        title="The NPU driver could not start",
        advice=(
            "The NPU voices fall back to Kokoro until it starts. The lines below say "
            'why: a missing or older firmware file ("-2", "request_firmware", '
            '"protocol") is fixed by newer amdnpu firmware and a reboot.'
        ),
        # The driver logs its probe at boot, so a ring buffer that has rolled past boot
        # shows nothing here until the next one. Start phrases only: a job timeout on a
        # running NPU is not a failed start.
        pattern=re.compile(
            r"amdxdna.*(probe with driver amdxdna failed|firmware load.*fail|"
            r"request_firmware|aie2_(init|hw_start|smu|psp)|psp.*fail|smu.*fail|"
            r"firmware protocol|SVA bind.*fail)",
            re.IGNORECASE,
        ),
        lasts_the_boot=True,
    ),
)

# "<6>[ 1234.567890] message": the priority, the seconds since boot, the text.
_KMSG_LINE = re.compile(r"^(?:<\d+>)?\[\s*(\d+\.\d+)\]\s?(.*)$")


@functools.cache
def _libc() -> ctypes.CDLL | None:
    # find_library runs ldconfig, too slow to repeat on every Host card load.
    name = ctypes.util.find_library("c") or "libc.so.6"
    try:
        return ctypes.CDLL(name, use_errno=True)
    except OSError:
        return None


def _syslog_read_all() -> str | None:
    """The kernel ring buffer, or None when syslog(2) is refused (no CAP_SYSLOG) or libc
    cannot be loaded. Only actions 10 (size) and 3 (read all) are ever passed: 3
    leaves the buffer intact, where 4 and 5 would wipe the record this check shows."""
    libc = _libc()
    if libc is None:
        return None
    klogctl = libc.klogctl
    klogctl.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    klogctl.restype = ctypes.c_int
    size = klogctl(_SYSLOG_ACTION_SIZE_BUFFER, None, 0)
    if size <= 0:
        return None
    buf = ctypes.create_string_buffer(size)
    read = klogctl(_SYSLOG_ACTION_READ_ALL, buf, size)
    if read < 0:
        return None
    return buf.raw[:read].decode("utf-8", errors="replace")


def _parse_log(text: str) -> list[tuple[float, str]]:
    lines: list[tuple[float, str]] = []
    for raw in text.splitlines():
        m = _KMSG_LINE.match(raw)
        if m is not None:
            lines.append((float(m.group(1)), m.group(2)))
    return lines


def _ago(at_s: float, uptime_s: float) -> str:
    ago = max(0, int(uptime_s - at_s))
    if ago < 3600:
        return f"{ago // 60} min ago"
    if ago < 86400:
        return f"{ago // 3600} h ago"
    return f"{ago // 86400} d ago"


def _events(hits: list[tuple[float, str]]) -> int:
    # Measured from an incident's first line, so a fault repeating every few seconds
    # for an hour counts as many, not one.
    count = 0
    start: float | None = None
    for t, _ in hits:
        if start is None or t - start > _EVENT_GAP_S:
            count += 1
            start = t
    return count


def log_findings(lines: list[tuple[float, str]], uptime_s: float) -> list[Finding]:
    findings: list[Finding] = []
    for rule in _LOG_RULES:
        hits = [(t, msg) for t, msg in lines if rule.pattern.search(msg)]
        if not hits:
            continue
        # The newest are the ones worth reading; the count says how many there were.
        shown = hits[-_EVIDENCE_MAX:]
        evidence = [
            f"{_ago(t, uptime_s)}: {_HEX_ADDR.sub('0x…', msg)[:_LINE_MAX]}"
            for t, msg in shown
        ]
        events = _events(hits)
        title = rule.title if events == 1 else f"{rule.title} ({events} times)"
        severity, advice = rule.severity, rule.advice
        if uptime_s - hits[-1][0] > _LOG_STALE_S and not rule.lasts_the_boot:
            severity = "note"
            title = f"{title}, last {_ago(hits[-1][0], uptime_s)}"
            advice = "From earlier this boot. Nothing to do unless it comes back."
        findings.append(Finding(rule.id, severity, title, advice, evidence))
    return findings


def read_sclk_mhz(drm: Path = Path("/sys/class/drm")) -> int | None:
    """The current shader clock in MHz: the `*` line of amdgpu's pp_dpm_sclk."""
    try:
        files = sorted(drm.glob("card*/device/pp_dpm_sclk"))
    except OSError:
        return None
    for path in files:
        try:
            text = path.read_text()
        except OSError:
            continue
        for line in text.splitlines():
            if line.rstrip().endswith("*"):
                m = re.search(r"(\d+)\s*Mhz", line, re.IGNORECASE)
                if m is not None:
                    return int(m.group(1))
    return None


def read_free_gib(proc: Path = Path("/proc")) -> tuple[float, float] | None:
    """(all free, free in 2 MiB-or-larger blocks) in GiB, from buddyinfo, so both
    figures count the same zones."""
    try:
        text = (proc / "buddyinfo").read_text()
    except OSError:
        return None
    page = 4096
    free = huge = 0
    for line in text.splitlines():
        head, _, counts = line.partition("zone")
        fields = counts.split()
        if not head or len(fields) < 2 or fields[0] not in ("Normal", "DMA32"):
            continue
        for order, count in enumerate(fields[1:]):
            if count.isdigit():
                size = int(count) * (page << order)
                free += size
                if order >= _HUGE_ORDER:
                    huge += size
    if not free:
        return None
    gib = 1 << 30
    return free / gib, huge / gib


def read_psi_some_avg10(proc: Path = Path("/proc")) -> float | None:
    try:
        text = (proc / "pressure" / "memory").read_text()
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("some "):
            m = re.search(r"avg10=([\d.]+)", line)
            if m is not None:
                return float(m.group(1))
    return None


def sensor_findings(
    temps_c: dict[str, float] | None,
    gpu_busy: float | None,
    sclk_mhz: int | None,
    psi_avg10: float | None,
    gpu_mem: host_metrics.GpuMem | None,
) -> list[Finding]:
    findings: list[Finding] = []
    for chip, value in sorted((temps_c or {}).items()):
        if chip.endswith("Tctl"):
            continue
        # Rounded, as the vitals show it, so "95 °C hot" there always has a finding.
        if round(value) >= TEMP_WARN_C:
            findings.append(
                Finding(
                    id=f"thermal.{chip.lower()}",
                    severity="critical"
                    if round(value) >= TEMP_CRITICAL_C
                    else "warning",
                    title=f"The {chip} is at {value:.0f} °C",
                    advice=(
                        "Hot enough to slow down soon. If it stays there, check the "
                        "vents and what is running in Ops vitals."
                    ),
                    evidence=[f"{chip} {value:.1f} °C"],
                )
            )
    if (
        gpu_busy is not None
        and sclk_mhz is not None
        and gpu_busy >= _BUSY_FOR_CLOCK
        and sclk_mhz <= _SCLK_STUCK_MHZ
    ):
        findings.append(
            Finding(
                id="power.gpu_clock_stuck",
                # A note: decode is bound by memory speed, so the power manager may
                # rightly hold the clock low while the GPU reads busy; one instant
                # cannot tell that from a stuck state.
                severity="note",
                title="The GPU is busy but its clock is low",
                advice=(
                    "This may be normal while the local model writes text, which waits "
                    "on memory rather than the clock. It is worth a look only if it "
                    "holds while images render."
                ),
                evidence=[f"busy {gpu_busy:.0f}%, shader clock {sclk_mhz} MHz"],
            )
        )
    if psi_avg10 is not None and psi_avg10 >= _PSI_WARN:
        findings.append(
            Finding(
                id="memory.pressure",
                severity="critical" if psi_avg10 >= _PSI_CRITICAL else "warning",
                title="The box is short of memory",
                advice=(
                    "Programs are waiting on memory reclaim, which is how this box's "
                    "freezes have started. Ops → Memory shows what to unload."
                ),
                evidence=[f"memory stalled {psi_avg10:.1f}% of the last 10 s"],
            )
        )
    if gpu_mem is not None and gpu_mem.gtt_total_bytes > 0:
        share = gpu_mem.gtt_used_bytes / gpu_mem.gtt_total_bytes
        if share >= _GTT_WARN:
            gib = 1 << 30
            findings.append(
                Finding(
                    id="memory.gtt_pressure",
                    severity="warning",
                    title="GPU memory is nearly full",
                    advice=(
                        "The next model load or render may be refused until something "
                        "is unloaded."
                    ),
                    evidence=[
                        f"{gpu_mem.gtt_used_bytes / gib:.1f} of "
                        f"{gpu_mem.gtt_total_bytes / gib:.1f} GiB in use"
                    ],
                )
            )
    return findings


def read_kfd_evicted_ms(sys_path: Path = Path("/sys")) -> dict[int, int]:
    """Each GPU process's total time with its queues evicted, by host pid.

    Kept per pid because the counter is cumulative per process: a restarted model
    starts again at 0, which a single summed figure would read as time going backward.
    """
    root = sys_path / "class" / "kfd" / "kfd" / "proc"
    out: dict[int, int] = {}
    try:
        entries = list(root.iterdir())
    except OSError:
        return out
    for entry in entries:
        if not entry.name.isdigit():
            continue
        total = 0
        try:
            for stats in entry.glob("stats_*/evicted_ms"):
                raw = stats.read_text().strip()
                if raw.isdigit():
                    total += int(raw)
        except OSError:
            continue
        out[int(entry.name)] = total
    return out


@dataclass(frozen=True)
class MemSample:
    at: float
    free_gib: float
    huge_gib: float
    evicted_ms: dict[int, int]


# Five-minute samples for a day: enough to say whether scattered memory comes with
# the GPU being paused, which one reading cannot.
SAMPLE_EVERY_S = 300.0
_HISTORY_LEN = 288
# The local model paused this long in an hour is felt as slowness; below it, the
# scatter is only a curiosity.
_EVICTED_ACTION_MS = 30_000
_IMPACT_WINDOW_S = 3600.0


class FragHistory:
    def __init__(self, maxlen: int = _HISTORY_LEN) -> None:
        self._samples: deque[MemSample] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(self, sample: MemSample) -> None:
        with self._lock:
            self._samples.append(sample)

    def samples(self) -> list[MemSample]:
        with self._lock:
            return list(self._samples)


HISTORY = FragHistory()


def sample(
    proc: Path = Path("/proc"), sys_path: Path = Path("/sys")
) -> MemSample | None:
    free = read_free_gib(proc)
    if free is None:
        return None
    return MemSample(time.time(), free[0], free[1], read_kfd_evicted_ms(sys_path))


def _scattered(s: MemSample) -> bool:
    return (
        s.free_gib >= _FRAG_MIN_FREE_GIB and s.huge_gib < s.free_gib * _FRAG_HUGE_SHARE
    )


def _paused_ms(window: list[MemSample]) -> int | None:
    """GPU pause time across the window, each process from its earliest reading in
    it, so one started mid-hour still counts. None when no process was seen twice."""
    now = window[-1]
    total = 0
    seen = False
    for pid, ms in now.evicted_ms.items():
        first = next(
            (s.evicted_ms[pid] for s in window[:-1] if pid in s.evicted_ms), None
        )
        if first is not None:
            seen = True
            total += max(0, ms - first)
    return total if seen else None


def fragmentation_finding(history: FragHistory) -> Finding | None:
    samples = history.samples()
    if not samples or not _scattered(samples[-1]):
        return None
    now = samples[-1]
    scattered_share = sum(map(_scattered, samples)) / len(samples)
    span_min = (now.at - samples[0].at) / 60
    span = f"{span_min / 60:.0f} h" if span_min >= 90 else f"{span_min:.0f} min"
    evidence = [
        f"now: {now.huge_gib:.1f} of {now.free_gib:.1f} GiB free is in runs of 2 MiB "
        "or more",
        f"scattered in {scattered_share:.0%} of {len(samples)} readings over {span}",
    ]
    window = [s for s in samples if now.at - s.at <= _IMPACT_WINDOW_S]
    paused = None
    # Only judge impact over most of an hour; a fresh supervisor has no baseline.
    long_enough = now.at - window[0].at >= _IMPACT_WINDOW_S / 2
    if long_enough:
        paused = _paused_ms(window)
        evidence.append(
            "no GPU programs ran through the last hour"
            if paused is None
            else f"GPU programs were paused {paused / 1000:.0f} s in the last hour"
        )
    if paused is not None and paused >= _EVICTED_ACTION_MS:
        return Finding(
            id="memory.fragmented",
            severity="warning",
            title="Scattered memory is pausing the local model (needs action)",
            advice=(
                "Free memory is in small scraps, and in the last hour the GPU had to "
                "stop its programs while memory was rearranged often enough to be "
                "felt as slowness. Power-cycling the box clears it for certain; the "
                "app cannot restart the machine yet. "
                "Ops → Update only drops the file cache, which helps a little: it "
                "keeps the local model loaded when there is room, so it does not "
                "free that memory back up."
            ),
            evidence=evidence,
        )
    return Finding(
        id="memory.fragmented",
        severity="note",
        title="Free memory is scattered (no action needed)",
        advice=(
            "The box has plenty of free memory, but in many small scraps rather "
            "than big runs, which is normal after days of uptime. It only matters "
            "if it pauses the local model; this check watches for that and will "
            "say needs action if it does."
            + ("" if long_enough else " It needs half an hour of readings first.")
        ),
        evidence=evidence,
    )


async def sample_forever(history: FragHistory = HISTORY) -> None:
    while True:
        try:
            got = await asyncio.to_thread(sample)
        except Exception:
            # A dead sampler would leave the check saying "needs readings" for good.
            logging.getLogger(__name__).exception("box health sample failed")
            got = None
        if got is not None:
            history.record(got)
        await asyncio.sleep(SAMPLE_EVERY_S)


_SEVERITY_ORDER = {"critical": 0, "warning": 1, "note": 2}


def check(
    read_log: Callable[[], str | None] = _syslog_read_all,
    proc: Path = Path("/proc"),
    drm: Path = Path("/sys/class/drm"),
    hwmon: Path = Path("/sys/class/hwmon"),
    history: FragHistory | None = None,
) -> BoxHealth:
    try:
        uptime_s = float((proc / "uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        uptime_s = 0.0
    text = read_log()
    lines = _parse_log(text) if text is not None else []
    findings = log_findings(lines, uptime_s) if lines else []
    findings += sensor_findings(
        temps_c=host_metrics.read_temps_c(hwmon),
        gpu_busy=host_metrics.read_gpu_busy_percent(drm),
        sclk_mhz=read_sclk_mhz(drm),
        psi_avg10=read_psi_some_avg10(proc),
        gpu_mem=host_metrics.read_amdgpu_mem(drm),
    )
    frag = fragmentation_finding(history if history is not None else HISTORY)
    if frag is not None:
        findings.append(frag)
    findings.sort(key=lambda f: _SEVERITY_ORDER.get(f.severity, 3))
    return BoxHealth(
        findings=findings,
        log_read=text is not None,
        log_reaches_s=lines[0][0] if lines else None,
    )
