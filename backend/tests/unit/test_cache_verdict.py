"""Gufo's cache verdict and cache log lines, read for the cache trace (`jbrain.cache_verdict`)."""

from jbrain import cache_verdict


def test_from_usage_keeps_only_named_fields_of_their_type() -> None:
    usage = {
        "prompt_tokens": 5,
        "gufo": {
            "cache_hit": True,
            "cache_disk_hit": "yes",
            "cache_restore_bytes": 2048,
            "cache_restore_ms": 12.345,
            "queue_ms": -1,
            "prefill_tokens": True,
            "cache_miss_reason": "evicted_by_release_99",
            "execution_plan": "secret-free but unneeded",
            "component_cache": {
                "remapped_bytes": 1024,
                "captured_checkpoint_ids": [1],
                "reuse": "live",
                "deepest_live_tokens": 40000,
                "deepest_ram_tokens": 30000,
            },
        },
    }
    assert cache_verdict.from_usage(usage) == {
        "cache_hit": True,
        "cache_restore_bytes": 2048,
        "cache_restore_ms": 12.3,
        "cache_miss_reason": "other",
        "remapped_bytes": 1024,
        "reuse": "live",
        "deepest_live_tokens": 40000,
        "deepest_ram_tokens": 30000,
    }


def test_from_usage_is_none_without_gufos_object() -> None:
    assert cache_verdict.from_usage({"prompt_tokens": 5}) is None
    assert cache_verdict.from_usage({"gufo": {}}) is None
    assert cache_verdict.from_usage(None) is None


_LOG = [
    "2026-12-21 12:00:00 [INFO] [http] request=1 event=completed status=200",
    "2026-12-21 12:00:01 [INFO] [cache] schema=component-cache-v1 event=acquire reuse=none"
    " selected_tokens=0 restored_bytes=0",
    "\x1b[32m2026-12-21 12:00:02 [INFO]\x1b[0m [cache] schema=component-cache-v1"
    " event=retention action=2 reason=1 tokens=181000 purpose=2 rank=3",
    "2026-12-21 12:00:03 [INFO] [cache] schema=component-cache-v1 event=acquire reuse=ram"
    " selected_tokens=30000",
    "2026-12-21 12:00:04 [WARN] [cache] schema=component-cache-v1 event=capture_refused"
    " reason=byte_capacity tokens=200000 bytes=9.5",
]


def test_parse_log_line_names_the_fields_and_retention_codes() -> None:
    assert cache_verdict.parse_log_line(_LOG[0]) is None
    assert cache_verdict.parse_log_line(_LOG[2]) == {
        "at": "2026-12-21 12:00:02",
        "event": "retention",
        "action": "removed",
        "reason": "byte_capacity",
        "tokens": 181000,
        "purpose": "continuation",
        "rank": 3,
    }


def test_summarize_log_counts_reuse_evictions_and_refusals() -> None:
    summary = cache_verdict.summarize_log(_LOG)
    assert summary["acquire"] == {"none": 1, "ram": 1}
    assert summary["retention"] == {"removed:byte_capacity": 1}
    assert summary["other"] == {"capture_refused": 1}
    assert (summary["first_at"], summary["last_at"]) == (
        "2026-12-21 12:00:01",
        "2026-12-21 12:00:04",
    )
    assert len(summary["events"]) == 4
