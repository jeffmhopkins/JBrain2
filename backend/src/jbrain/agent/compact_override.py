"""The owner's own compaction levels, set in Server settings → Engine & models (owner, 2026-12-09).

Its own module so the settings store can hand one over without importing the replay code."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CompactOverride:
    """The owner's suggest and force levels in tokens; None keeps that level's default."""

    suggest: int | None = None
    force: int | None = None
