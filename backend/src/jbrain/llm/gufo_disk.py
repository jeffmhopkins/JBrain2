"""What Gufo keeps of starting prompts on the SSD, for the Context sheet's Disk cache tab and the
Ops engine sheet (owner, 2026-12-30: "that should be somewhere described and shown in the UI").

The pooled engine's disk store was files the api wrote itself, so it could list them. Gufo's
disk tier lives inside the engine: the api only sets its size and says per request whether a
call may write to it (`gufo_cache.apply`). What is on it comes from Gufo's own listing,
`GET /cache` (served with `--cache-events`), which gives each checkpoint's depth in tokens,
tier, size and last use, and by its own rule no prompt text. So each disk checkpoint is named
here by the keeper's prime it came from: a prime is a model call under `PRIME_PURPOSE`, its
subject the prompt's name, and its checkpoints sit within a few tokens of its prompt's length
(the end of the system turns and tools, the prompt before the reply, the one token after).
A prompt's newest prime is its current version; an earlier one is a version a later change
of the prompt replaced, which stays until the folder needs its room.

Gufo reports each checkpoint's size as it reports it, so a chunk two versions share may count
in both: the listed sizes can add up past what the folder holds.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, TypeGuard

from pydantic import BaseModel

# The purpose a keeper prime is recorded under (`warm_keeper.WarmKeeper._prime`). Its subject
# names the prompt.
PRIME_PURPOSE = "Saving a starting prompt to the SSD"
# How far below a prime's prompt length one of its checkpoints may sit: the prime's own user
# turn ("warmup") and the generation prefix come after the system turns and tools.
_BELOW = 64
# The one token a prime generates.
_ABOVE = 2
# The days of writes the sheet charts, today included.
WRITE_DAYS = 7


class DiskPromptOut(BaseModel):
    name: str
    tokens: int
    bytes: int
    # When the prime that wrote it finished, and when Gufo last restored it (Unix seconds).
    saved_at: float | None = None
    used_at: float | None = None
    # The prompt's newest version; an older one waits for eviction.
    current: bool = True


class DiskWritesDayOut(BaseModel):
    # The owner's local date, ISO.
    day: str
    bytes: int


class PromptDiskOut(BaseModel):
    model: str
    # "ok"; else why nothing is listed: "no_disk_tier" (this model saves nothing to the SSD),
    # "not_loaded" (Gufo answers only for a resident model), "unreadable" (no listing: an
    # engine started before `--cache-events`, or one that did not answer).
    status: str = "ok"
    budget_bytes: int = 0
    held_bytes: int = 0
    prompts: list[DiskPromptOut] = []
    older: list[DiskPromptOut] = []
    # Disk checkpoints no prime accounts for: written before the keeper named its primes, or
    # by a version whose prime fell out of the record.
    other_count: int = 0
    other_bytes: int = 0
    # Bytes every on-box call queued for the SSD, per day, oldest first, today last.
    writes: list[DiskWritesDayOut] = []


@dataclass(frozen=True)
class Prime:
    """One version of a starting prompt: its name and length, when it was last sent, and when a
    send last wrote it to the SSD (None when every send found it there)."""

    name: str
    tokens: int
    at: float
    wrote_at: float | None = None


@dataclass(frozen=True)
class DiskEntry:
    depth: int
    bytes: int
    used_at: float | None


def disk_entries(listing: object) -> list[DiskEntry]:
    """The disk tier's checkpoints in a `GET /cache` body. Anything malformed is skipped."""
    entries = listing.get("entries") if isinstance(listing, dict) else None
    out: list[DiskEntry] = []
    for e in entries if isinstance(entries, list) else ():
        if not isinstance(e, dict) or e.get("tier") != "disk":
            continue
        depth, size, used = e.get("depth_tokens"), e.get("bytes"), e.get("last_used_at")
        if not _count(depth) or not _count(size):
            continue
        out.append(DiskEntry(int(depth), int(size), float(used) if _count(used) else None))
    return out


def _count(v: object) -> TypeGuard[int | float]:
    return isinstance(v, int | float) and not isinstance(v, bool) and v > 0


def name_entries(
    entries: Sequence[DiskEntry], primes: Sequence[Prime]
) -> tuple[list[DiskPromptOut], list[DiskPromptOut], int, int]:
    """(current prompts, older versions, other count, other bytes). Each checkpoint goes to the
    prime whose prompt length it sits nearest, the newer on a tie; a prime's checkpoints make
    one row. Two versions of one prompt with the same length cannot be told apart."""
    newest = sorted(primes, key=lambda p: -p.at)
    latest: dict[str, Prime] = {}
    for p in newest:
        latest.setdefault(p.name, p)
    rows: dict[Prime, DiskPromptOut] = {}
    other_count = other_bytes = 0
    for e in entries:
        # The nearest fit, not the newest: consecutive versions of jerv's prompt often differ by
        # a few tokens, so an old version's checkpoint fits the new one's window too.
        fits = [p for p in newest if p.tokens - _BELOW <= e.depth <= p.tokens + _ABOVE]
        owner = min(fits, key=lambda p: abs(e.depth - p.tokens), default=None)
        if owner is None:
            other_count += 1
            other_bytes += e.bytes
            continue
        row = rows.get(owner)
        if row is None:
            rows[owner] = DiskPromptOut(
                name=owner.name,
                tokens=owner.tokens,
                bytes=e.bytes,
                saved_at=owner.wrote_at,
                used_at=e.used_at,
                current=latest[owner.name] is owner,
            )
        else:
            row.bytes += e.bytes
            if e.used_at is not None and (row.used_at is None or e.used_at > row.used_at):
                row.used_at = e.used_at
    ordered = sorted(rows.values(), key=lambda r: -(r.used_at or r.saved_at or 0))
    return (
        [r for r in ordered if r.current],
        [r for r in ordered if not r.current],
        other_count,
        other_bytes,
    )


def writes_by_day(totals: Mapping[date, int], today: date) -> list[DiskWritesDayOut]:
    """`WRITE_DAYS` days ending today, a day with no writes at 0."""
    days = [today - timedelta(days=n) for n in range(WRITE_DAYS - 1, -1, -1)]
    return [DiskWritesDayOut(day=d.isoformat(), bytes=int(totals.get(d, 0))) for d in days]


def primes_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[Prime]:
    """One `Prime` per (name, length) from the record of prime calls (`model_calls.disk_primes`):
    the keeper resends jerv's every ten minutes, and each resend of one version is that version."""
    found: dict[tuple[str, int], Prime] = {}
    for r in rows:
        name, tokens, at = r.get("name"), r.get("tokens"), r.get("at")
        if not name or not _count(tokens) or not _count(at):
            continue
        key = (str(name), int(tokens))
        wrote = float(at) if r.get("wrote") else None
        was = found.get(key)
        if was is None:
            found[key] = Prime(key[0], key[1], float(at), wrote)
            continue
        wrote_at = max((w for w in (was.wrote_at, wrote) if w is not None), default=None)
        found[key] = Prime(key[0], key[1], max(was.at, float(at)), wrote_at)
    return list(found.values())
