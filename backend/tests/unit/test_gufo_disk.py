"""The owner's SSD view of Gufo's starting prompts (`llm/gufo_disk.py`): Gufo's listing names no
prompt, so each disk checkpoint is named by the keeper's prime it fits, and a prompt's newest
version is told apart from the older ones waiting for eviction."""

from datetime import date

from jbrain.llm import gufo_disk
from jbrain.llm.gufo_disk import DiskEntry, Prime


def _listing(*entries: object) -> dict[str, object]:
    return {"sequence": 9, "entries": list(entries)}


def test_only_well_formed_disk_entries_are_read() -> None:
    body = _listing(
        {"tier": "disk", "depth_tokens": 62_590, "bytes": 1_900_000_000, "last_used_at": 50},
        {"tier": "ram", "depth_tokens": 500_000, "bytes": 7_000_000_000, "last_used_at": 60},
        {"tier": "disk", "depth_tokens": "62k", "bytes": 1},
        {"tier": "disk", "depth_tokens": 10, "bytes": True},
        "junk",
    )
    assert gufo_disk.disk_entries(body) == [DiskEntry(62_590, 1_900_000_000, 50.0)]
    assert gufo_disk.disk_entries({"entries": None}) == []
    assert gufo_disk.disk_entries([]) == []


def test_checkpoints_are_named_by_the_newest_prime_they_fit() -> None:
    primes = [
        Prime("jerv", 62_607, at=300.0, wrote_at=300.0),
        Prime("jerv", 61_917, at=200.0, wrote_at=200.0),
        Prime("teacher", 5_645, at=250.0, wrote_at=None),
    ]
    entries = [
        # jerv's current version: its system-and-tools end and its prompt before the reply.
        DiskEntry(62_590, 1_000, 400.0),
        DiskEntry(62_604, 900, 410.0),
        DiskEntry(61_910, 2_000, None),
        DiskEntry(5_640, 300, 100.0),
        # Fits no prime: written before primes were named.
        DiskEntry(174_000, 4_600, 90.0),
    ]
    current, older, other_count, other_bytes = gufo_disk.name_entries(entries, primes)
    assert [(r.name, r.tokens, r.bytes, r.used_at) for r in current] == [
        ("jerv", 62_607, 1_900, 410.0),
        ("teacher", 5_645, 300, 100.0),
    ]
    assert current[0].saved_at == 300.0 and current[1].saved_at is None
    assert [(r.name, r.tokens, r.current) for r in older] == [("jerv", 61_917, False)]
    assert (other_count, other_bytes) == (1, 4_600)


def test_resends_of_one_version_are_one_prime_saved_when_last_written() -> None:
    rows = [
        {"name": "jerv", "tokens": 62_607, "at": 100.0, "wrote": True},
        {"name": "jerv", "tokens": 62_607, "at": 700.0, "wrote": False},
        {"name": "jerv", "tokens": 62_607, "at": 1300.0, "wrote": False},
        {"name": "", "tokens": 9, "at": 5.0, "wrote": True},
        {"name": "archivist", "tokens": None, "at": 5.0, "wrote": True},
    ]
    assert gufo_disk.primes_from_rows(rows) == [Prime("jerv", 62_607, 1300.0, 100.0)]


def test_writes_fill_every_day_of_the_week_oldest_first() -> None:
    today = date(2026, 12, 30)
    out = gufo_disk.writes_by_day({date(2026, 12, 29): 5, date(2026, 12, 20): 9}, today)
    assert [w.day for w in out] == [f"2026-12-{d}" for d in range(24, 31)]
    assert [w.bytes for w in out] == [0, 0, 0, 0, 0, 5, 0]


def test_a_checkpoint_goes_to_the_version_it_sits_nearest() -> None:
    """Consecutive versions of jerv's prompt can differ by a few tokens, so an old version's
    checkpoint also fits the new one's window: it must still count as the old version."""
    primes = [Prime("jerv", 62_617, at=300.0), Prime("jerv", 62_607, at=200.0)]
    entries = [DiskEntry(62_614, 1_000, 5.0), DiskEntry(62_604, 2_000, 4.0)]
    current, older, _count, _bytes = gufo_disk.name_entries(entries, primes)
    assert [(r.tokens, r.bytes) for r in current] == [(62_617, 1_000)]
    assert [(r.tokens, r.bytes) for r in older] == [(62_607, 2_000)]
