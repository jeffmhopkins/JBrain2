"""Live GPU-sharing health: KFD queue evictions per process, and free 2 MiB blocks.

Two ROCm processes on this APU (Gufo and ComfyUI) hard-hung the box on 2026-12-18. The
suspect is host memory compaction: when the kernel migrates a page a ROCm process's GPU work
depends on, KFD evicts every queue of that process until the page is restored, and the
eviction path had races until kernel 6.18.68 / 7.3.8. Both halves are readable without a
shell, so a supervised test render can be watched rather than guessed at:

- `/sys/class/kfd/kfd/proc/<pid>/stats_<gpuid>/evicted_ms` is how long KFD has held that
  process's queues evicted, cumulatively. Climbing during a render means compaction (or a
  userptr/SVM invalidation) is evicting it.
- `/proc/buddyinfo` order 9 and up is free memory in 2 MiB-or-larger blocks. Gufo's pool and
  TTM's huge pages want those; when they run short the kernel compacts, which is the trigger.

Like `host_settings`, everything comes from /proc and /sys, which Docker maps from the host
without namespacing these paths. The pids are the HOST's, so they do not match the api
container's own view; the supervisor's process list names them.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# A 2 MiB block is order 9 with 4 KiB pages.
_HUGE_ORDER = 9
_PAGE_BYTES = 4096
_GIB = 1 << 30


@dataclass(frozen=True)
class KfdProcess:
    pid: int
    # Cumulative ms this process's queues were evicted, summed over its GPUs. None when the
    # kernel does not expose the counter.
    evicted_ms: int | None
    # Hardware queues it holds (gfx1151 maps eight across all processes).
    queues: int


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def kfd_processes(sys_path: Path = Path("/sys")) -> list[KfdProcess]:
    """Every process KFD knows, most-evicted first. Empty on a box without KFD."""
    root = sys_path / "class" / "kfd" / "kfd" / "proc"
    try:
        entries = [p for p in root.iterdir() if p.name.isdigit()]
    except OSError:
        return []
    out: list[KfdProcess] = []
    for entry in entries:
        total: int | None = None
        for stats in entry.glob("stats_*"):
            raw = _read(stats / "evicted_ms")
            if raw is not None and raw.isdigit():
                total = (total or 0) + int(raw)
        try:
            queues = sum(1 for q in (entry / "queues").iterdir() if q.name.isdigit())
        except OSError:
            queues = 0
        out.append(KfdProcess(pid=int(entry.name), evicted_ms=total, queues=queues))
    return sorted(out, key=lambda p: (p.evicted_ms or 0, p.pid), reverse=True)


def huge_free_gib(proc: Path = Path("/proc")) -> float | None:
    """Free memory in blocks of 2 MiB or more, over the Normal and DMA32 zones.

    None when buddyinfo is unreadable, never 0, so a screen cannot mistake "unknown" for
    "fragmented"."""
    text = _read(proc / "buddyinfo")
    if not text:
        return None
    total = 0
    for line in text.splitlines():
        # "Node 0, zone   Normal   1203  ...  12" — counts per order from 0 upward.
        head, _, counts = line.partition("zone")
        fields = counts.split()
        if not head or len(fields) < 2 or fields[0] not in ("Normal", "DMA32"):
            continue
        for order, count in enumerate(fields[1:]):
            if order >= _HUGE_ORDER and count.isdigit():
                total += int(count) * (_PAGE_BYTES << order)
    return round(total / _GIB, 1)
