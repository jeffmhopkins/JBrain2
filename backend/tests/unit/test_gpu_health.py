"""KFD queue evictions and free 2 MiB blocks (jbrain.gpu_health): the readings a render
beside Gufo is watched by, after two ROCm processes hard-hung the box on 2026-12-18."""

from pathlib import Path

from jbrain.gpu_health import huge_free_gib, kfd_processes


def _kfd_proc(sys_path: Path, pid: int, evicted: dict[str, str], queues: int) -> None:
    root = sys_path / "class" / "kfd" / "kfd" / "proc" / str(pid)
    for gpu, ms in evicted.items():
        (root / f"stats_{gpu}").mkdir(parents=True)
        (root / f"stats_{gpu}" / "evicted_ms").write_text(ms + "\n")
    for q in range(queues):
        (root / "queues" / str(q)).mkdir(parents=True)
    root.mkdir(parents=True, exist_ok=True)


def test_processes_sum_their_evictions_and_sort_most_evicted_first(tmp_path: Path) -> None:
    _kfd_proc(tmp_path, 100, {"4096": "20"}, queues=3)
    _kfd_proc(tmp_path, 200, {"4096": "4500", "8192": "500"}, queues=2)
    _kfd_proc(tmp_path, 300, {}, queues=0)
    procs = kfd_processes(tmp_path)
    assert [(p.pid, p.evicted_ms, p.queues) for p in procs] == [
        (200, 5000, 2),
        (100, 20, 3),
        (300, None, 0),
    ]


def test_no_kfd_means_no_processes(tmp_path: Path) -> None:
    assert kfd_processes(tmp_path) == []


def test_huge_free_counts_only_2mib_blocks_and_up_in_normal_zones(tmp_path: Path) -> None:
    # Orders 0..10. Normal: 3 order-9 blocks (6 MiB) + 2 order-10 (8 MiB) = 14 MiB.
    normal = "  ".join(["999"] * 9 + ["3", "2"])
    dma = "  ".join(["0"] * 10 + ["512"])  # 512 order-10 blocks = 2 GiB
    (tmp_path / "buddyinfo").write_text(
        f"Node 0, zone      DMA      1 1 1 1 1 1 1 1 1 1 1\n"
        f"Node 0, zone    DMA32 {dma}\n"
        f"Node 0, zone   Normal {normal}\n"
    )
    assert huge_free_gib(tmp_path) == round((2 * 1024 + 14) / 1024, 1)


def test_unreadable_buddyinfo_is_unknown_not_zero(tmp_path: Path) -> None:
    assert huge_free_gib(tmp_path) is None
