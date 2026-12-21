"""Gufo's own account of one request's prompt cache, kept with the call that made it.

On the pooled engine the box placed every conversation in a slot and saved it to disk, so its
own counters said why a turn read its prompt cold. On Gufo the engine keeps its cache and the
box sees only `cached_tokens`: a turn that re-read 180k tokens looks the same whether Gufo
evicted its checkpoint, the prompt changed early, or no checkpoint was ever kept. Gufo says
which on every response, in `usage.gufo` (gufo:docs/internal/cache.md "Observing it"), and the
owner asked for that trace after prefill rose on the switch (2026-12-21).

Only named numeric, boolean and enumerated fields are kept: Gufo's telemetry carries no prompt
text by its own rule, and an allowlist keeps it that way if a later release adds a field.
"""

from __future__ import annotations

import re
from typing import Any

_INTS = (
    "cache_common_prefix_tokens",
    "cache_checkpoint_tokens",
    "cache_restore_bytes",
    "cache_snapshot_bytes",
    "cache_disk_queued_bytes",
    "prefill_tokens",
    "prefill_chunks",
    "queue_depth_at_submit",
    "resident_requests_at_admission",
)
_FLOATS = (
    "cache_restore_ms",
    "cache_snapshot_ms",
    "cache_disk_enqueue_ms",
    "queue_ms",
    "shared_prefix_wait_ms",
    "prefill_ms",
    "ttft_ms",
)
_BOOLS = ("cache_hit", "cache_disk_hit")
# `component_cache` says which tier served the call and how deep each held the prompt, which
# the top-level fields give only on a miss.
_COMPONENT_INTS = (
    "remapped_bytes",
    "shared_payload_bytes",
    "deepest_live_tokens",
    "deepest_ram_tokens",
    "deepest_disk_tokens",
    "selected_tokens",
    "prefilled_tokens",
)
REUSE_TIERS = frozenset({"live", "ram", "disk", "none"})
# Gufo's miss reasons; anything else is recorded as "other" so the column stays enumerable.
MISS_REASONS = frozenset(
    {"no_checkpoint", "prefix_changed", "input_changed", "no_compatible_boundary", "disabled"}
)


def _count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _ms(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return round(float(value), 1)


def from_usage(usage: Any) -> dict[str, object] | None:
    """The cache fields of a response's `usage.gufo`, None when it carries none (any engine
    but Gufo, or a usage block without the object)."""
    gufo = usage.get("gufo") if isinstance(usage, dict) else None
    if not isinstance(gufo, dict):
        return None
    out: dict[str, object] = {}
    for key in _BOOLS:
        if isinstance(gufo.get(key), bool):
            out[key] = gufo[key]
    for key in _INTS:
        if (n := _count(gufo.get(key))) is not None:
            out[key] = n
    for key in _FLOATS:
        if (ms := _ms(gufo.get(key))) is not None:
            out[key] = ms
    reason = gufo.get("cache_miss_reason")
    if isinstance(reason, str) and reason:
        out["cache_miss_reason"] = reason if reason in MISS_REASONS else "other"
    component = gufo.get("component_cache")
    if isinstance(component, dict):
        for key in _COMPONENT_INTS:
            if (n := _count(component.get(key))) is not None:
                out[key] = n
        tier = component.get("reuse")
        if isinstance(tier, str) and tier:
            out["reuse"] = tier if tier in REUSE_TIERS else "other"
    return out or None


# Gufo's cache log lines (gufo:docs/internal/cache.md "Observing it"): `<time> [LEVEL] [cache]
# schema=component-cache-v1 event=<name> key=value ...`, some without the schema tag.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PAIR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\S+)")
# The `retention` line's numeric codes, in Gufo's words (gufo:src/runtime/cache/retention.hpp).
RETENTION_ACTIONS = ("admitted", "refused", "removed", "touched")
RETENTION_REASONS = (
    "captured",
    "byte_capacity",
    "record_capacity",
    "exact_replacement",
    "edited_tail",
    "capture_failure",
    "cancelled",
    "invalid",
    "explicit",
    "shutdown",
)
RETENTION_PURPOSES = ("retry", "history", "continuation", "branch_point")
# Gufo's Logger stamps `%Y-%m-%d %H:%M:%S` in local time, then `[LEVEL] [component]`.
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def _value(raw: str) -> object:
    if re.fullmatch(r"-?[0-9]+", raw):
        return int(raw)
    if re.fullmatch(r"-?[0-9]+\.[0-9]+", raw):
        return float(raw)
    return raw


def _named(codes: tuple[str, ...], value: object) -> object:
    return codes[value] if isinstance(value, int) and 0 <= value < len(codes) else value


def parse_log_line(line: str) -> dict[str, object] | None:
    """One Gufo cache log line as its fields, with `at` (the line's own timestamp) and the
    retention codes named; None for any other line."""
    line = _ANSI.sub("", line).strip()
    if "[cache]" not in line or "event=" not in line:
        return None
    head, _, body = line.partition("[cache]")
    stamp = _STAMP.match(head)
    fields: dict[str, object] = {"at": stamp.group(1) if stamp else None}
    for key, raw in _PAIR.findall(body):
        if key != "schema":
            fields[key] = _value(raw)
    if fields.get("event") == "retention":
        fields["action"] = _named(RETENTION_ACTIONS, fields.get("action"))
        fields["reason"] = _named(RETENTION_REASONS, fields.get("reason"))
        fields["purpose"] = _named(RETENTION_PURPOSES, fields.get("purpose"))
    return fields


def summarize_log(lines: list[str]) -> dict[str, Any]:
    """Gufo's cache lines in a log tail, parsed, with counts: where each request's reuse came
    from (`acquire` by `reuse`), why checkpoints left RAM (`retention` removals and refusals by
    reason), and every refused or skipped capture by event."""
    events = [e for line in lines if (e := parse_log_line(line)) is not None]
    acquire: dict[str, int] = {}
    retention: dict[str, int] = {}
    other: dict[str, int] = {}
    for e in events:
        name = str(e.get("event"))
        if name == "acquire":
            key = str(e.get("reuse"))
            acquire[key] = acquire.get(key, 0) + 1
        elif name == "retention":
            key = f"{e.get('action')}:{e.get('reason')}"
            retention[key] = retention.get(key, 0) + 1
        else:
            other[name] = other.get(name, 0) + 1
    return {
        "first_at": events[0]["at"] if events else None,
        "last_at": events[-1]["at"] if events else None,
        "acquire": acquire,
        "retention": retention,
        "other": other,
        "events": events,
    }
