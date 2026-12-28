"""Clips cast with sound or motion (JPANEL_CAST_PLAN.md K3): an MP4 the api made, offered to
one TV under a one-time name the way a notice's frame is.

On disk, not in memory: the container has 128 MB and a video can be gigabytes,
so the upload is written in chunks as it arrives and served in chunks as the TV reads it.
The TV's player seeks with HTTP ranges, so `/media/<nonce>.mp4` answers them.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

#: The most a clip may be: about half an hour of a 1080p render at its own quality, which
#: the api sends as it is when the TV decodes it (backend jbrain/cast/clip.py).
MAX_BYTES = 2 * 1024 * 1024 * 1024
#: The most all clips on offer may hold at once: two full-size clips, as when one video goes
#: to two TVs (each takes its own upload).
MAX_TOTAL_BYTES = 2 * MAX_BYTES
#: One fixed folder, emptied when the sidecar starts: a clip left by a crash or an OOM kill
#: is never served again, and there is no terminal to clear it by hand (CLAUDE.md #10).
ROOT = Path(os.environ.get("CAST_MEDIA_DIR", "/tmp/cast-media"))
CHUNK = 1024 * 1024
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


class Source(Protocol):
    def read(self, n: int, /) -> bytes: ...


class Sink(Protocol):
    def write(self, b: bytes, /) -> object: ...


class BadClip(ValueError):
    """The upload was short, or is not an MP4."""


class Full(Exception):
    """The clips on offer already hold MAX_TOTAL_BYTES."""


class Media:
    """The clips on offer, by nonce, each until its cast is over."""

    def __init__(
        self,
        root: Path = ROOT,
        now: Callable[[], float] = time.time,
        max_total: int = MAX_TOTAL_BYTES,
    ):
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True, exist_ok=True)
        self._root = root
        self._now = now
        self._max_total = max_total
        self._lock = threading.Lock()
        self._live: dict[str, float] = {}
        # The cast each clip is playing under, so a stop or a replacement frees its disk.
        self._casts: dict[str, str] = {}

    def receive(self, body: Source, length: int, ttl_s: float) -> str:
        """Write `length` bytes of `body` as a new clip and offer it for `ttl_s`. Raises
        BadClip for a short upload or one that is not an MP4, and Full when it would take
        the clips on offer past MAX_TOTAL_BYTES, keeping nothing."""
        self.sweep()
        if self.held() + length > self._max_total:
            raise Full
        nonce = secrets.token_hex(16)
        part = self._root / f"{nonce}.part"
        try:
            left = length
            with part.open("wb") as out:
                while left > 0:
                    chunk = body.read(min(CHUNK, left))
                    if not chunk:
                        raise BadClip("the upload ended early")
                    out.write(chunk)
                    left -= len(chunk)
            with part.open("rb") as f:
                head = f.read(12)
            # Every MP4 opens with its `ftyp` box; the player takes nothing else from us.
            if head[4:8] != b"ftyp":
                raise BadClip("not an MP4")
            os.replace(part, self._root / f"{nonce}.mp4")
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        with self._lock:
            self._live[nonce] = self._now() + ttl_s
        return nonce

    def held(self) -> int:
        return sum(p.stat().st_size for p in self._root.glob("*") if p.is_file())

    def path(self, nonce: str) -> Path | None:
        self.sweep()
        with self._lock:
            until = self._live.get(nonce)
        if until is None or until <= self._now():
            return None
        p = self._root / f"{nonce}.mp4"
        return p if p.is_file() else None

    def bind(self, cast_id: str, nonce: str) -> None:
        with self._lock:
            if nonce in self._live:
                self._casts[cast_id] = nonce

    def drop_cast(self, cast_id: str) -> None:
        """The clip the cast played, once the cast is over: stopped, or replaced on its TV."""
        with self._lock:
            nonce = self._casts.pop(cast_id, None)
        if nonce is not None:
            self.drop(nonce)

    def drop(self, nonce: str) -> None:
        with self._lock:
            self._live.pop(nonce, None)
            for k in [k for k, v in self._casts.items() if v == nonce]:
                del self._casts[k]
        (self._root / f"{nonce}.mp4").unlink(missing_ok=True)

    def sweep(self) -> None:
        now = self._now()
        with self._lock:
            gone = [k for k, until in self._live.items() if until <= now]
            for k in gone:
                del self._live[k]
            for k in [k for k, v in self._casts.items() if v in gone]:
                del self._casts[k]
        for k in gone:
            (self._root / f"{k}.mp4").unlink(missing_ok=True)

    def close(self) -> None:
        shutil.rmtree(self._root, ignore_errors=True)


def drain(body: Source, length: int) -> None:
    """Read and discard `length` bytes of an upload that is refused after it was sized."""
    left = length
    while left > 0:
        chunk = body.read(min(CHUNK, left))
        if not chunk:
            return
        left -= len(chunk)


def byte_range(header: str, size: int) -> tuple[int, int] | None:
    """The `(start, end)` (inclusive) a Range header asks of `size` bytes, or None for the
    whole file. Raises ValueError for a range that cannot be served (a 416)."""
    if not header:
        return None
    m = _RANGE.match(header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        raise ValueError(header)
    if not m.group(1):
        # "bytes=-N": the last N bytes.
        n = int(m.group(2))
        if n == 0:
            raise ValueError(header)
        return max(0, size - n), size - 1
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else size - 1
    if start >= size or end < start:
        raise ValueError(header)
    return start, min(end, size - 1)


def copy_range(src: Path, out: Sink, start: int, length: int) -> None:
    with src.open("rb") as f:
        f.seek(start)
        left = length
        while left > 0:
            chunk = f.read(min(CHUNK, left))
            if not chunk:
                return
            out.write(chunk)
            left -= len(chunk)
