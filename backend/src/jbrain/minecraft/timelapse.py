"""The Minecraft bot's time-lapses (docs/plans/MINECRAFT_BOT_PLAN.md §B3).

A recorded goal keeps a chase-camera frame every `every_s` seconds and after each verb,
captioned with the goal's clock and the verb running. It makes no model calls: each frame
is a `look` and a render, through the same camera locks as the debug look and `bot_look`,
so a frame that can't get its turn soon is skipped rather than queued. When the goal ends
its frames become one MP4 (`media.frames_to_mp4`), a handful of stills are kept, and the
sweep keeps only the newest goals' media.

Frames and videos are blobs in their own storage namespace (`minecraft-media`): no other
feature can name one, so a delete asks only `app.bot_media` whether another row still holds
its digest (identical frames share one). The rows are owner-only (migration 0428).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog
from PIL import Image, ImageDraw
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import media
from jbrain.db.session import SessionContext, scoped_session
from jbrain.minecraft import bot as mc_bot
from jbrain.minecraft import textures
from jbrain.storage import BlobStore, FsBlobStore

log = structlog.get_logger(__name__)

NAMESPACE = "minecraft-media"
EVERY_S_DEFAULT = 10
EVERY_S_MIN = 5
EVERY_S_MAX = 60
# 240 frames at 4 a second is a minute of video: a 20-minute goal at one frame each 10 s,
# with room for the frames after each verb.
FRAMES_MAX = 240
VIDEO_FPS = 4
# What the sweep keeps: the newest recorded goals, under a cap on all their bytes.
RUNS_KEPT = 30
BYTES_KEPT = 2 * 1024**3
# Once a goal's video is made, this many of its frames stay, evenly spread, for a glance.
STILLS_KEPT = 8
JPEG_QUALITY = 80
# A blob no row names is garbage once it is older than this: `add` writes its row first and
# the blob just after, and a run's rows can go with its chat (ON DELETE CASCADE) unseen here.
ORPHAN_AGE_S = 3600.0
# Held by every write that adds a blob or deletes one: identical frames share a file, so "no
# row names it" and the unlink must not be split by another frame's row and its no-op put.
_BLOB_LOCK = 0x6D63_6D65_6469_61  # "mcmedia"
_LOCK_SQL = text("SELECT pg_advisory_xact_lock(:k)")
CAPTION_H = 22


def caption(jpeg: bytes, line: str) -> bytes:
    """A frame with a dark band along its bottom and `line` written in it."""
    with Image.open(io.BytesIO(jpeg), formats=["JPEG", "PNG"]) as im:
        im = im.convert("RGB")
        draw = ImageDraw.Draw(im, "RGBA")
        draw.rectangle((0, im.height - CAPTION_H, im.width, im.height), fill=(0, 0, 0, 150))
        draw.text((8, im.height - CAPTION_H + 5), line[:90], fill=(240, 240, 240))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=JPEG_QUALITY)
        return buf.getvalue()


def clock_text(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60:02d}:{s % 60:02d}"


def stills(frames: list[int], keep: int = STILLS_KEPT) -> set[int]:
    """Which frame numbers stay once the video is made: `keep` of them, evenly spread,
    first and last included."""
    if len(frames) <= keep:
        return set(frames)
    step = (len(frames) - 1) / (keep - 1)
    return {frames[round(i * step)] for i in range(keep)}


class Media:
    """A goal's frames and videos: the blobs, and their rows in `app.bot_media`."""

    def __init__(self, maker: async_sessionmaker[AsyncSession], blobs: FsBlobStore) -> None:
        self._maker = maker
        self._blobs = blobs

    async def add(self, ctx: SessionContext, run_id: str, kind: str, n: int, data: bytes) -> None:
        # The row first, so a refused or duplicate one leaves no blob that nothing names.
        sha = hashlib.sha256(data).hexdigest()
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(_LOCK_SQL, {"k": _BLOB_LOCK})
            made = (
                await s.execute(
                    text(
                        "INSERT INTO app.bot_media (run_id, kind, n, sha256, bytes)"
                        " VALUES (CAST(:run AS uuid), :kind, :n, :sha, :bytes)"
                        " ON CONFLICT (run_id, kind, n) DO NOTHING RETURNING id"
                    ),
                    {"run": run_id, "kind": kind, "n": n, "sha": sha, "bytes": len(data)},
                )
            ).first()
            if made is not None:
                await self._blobs.put(data)

    async def listing(self, ctx: SessionContext, run_id: str) -> list[dict[str, Any]]:
        async with scoped_session(self._maker, ctx) as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT kind, n, bytes, at FROM app.bot_media"
                        " WHERE run_id = CAST(:run AS uuid) ORDER BY kind, n"
                    ),
                    {"run": run_id},
                )
            ).all()
        return [{"kind": r.kind, "n": r.n, "bytes": r.bytes, "at": r.at.isoformat()} for r in rows]

    async def get(self, ctx: SessionContext, run_id: str, kind: str, n: int) -> bytes | None:
        async with scoped_session(self._maker, ctx) as s:
            sha = (
                await s.execute(
                    text(
                        "SELECT sha256 FROM app.bot_media"
                        " WHERE run_id = CAST(:run AS uuid) AND kind = :kind AND n = :n"
                    ),
                    {"run": run_id, "kind": kind, "n": n},
                )
            ).scalar_one_or_none()
        if sha is None:
            return None
        try:
            return await self._blobs.get(sha)
        except FileNotFoundError:
            # Swept between the row's read and the file's.
            return None

    async def _drop(self, ctx: SessionContext, where: str, params: dict[str, Any]) -> int:
        """Delete the rows `where` picks, then each blob no row names any more."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(_LOCK_SQL, {"k": _BLOB_LOCK})
            gone = (
                (
                    await s.execute(
                        text(f"DELETE FROM app.bot_media WHERE {where} RETURNING sha256"), params
                    )
                )
                .scalars()
                .all()
            )
            shas = sorted(set(gone))
            held = set(
                (
                    await s.execute(
                        text("SELECT DISTINCT sha256 FROM app.bot_media WHERE sha256 = ANY(:s)"),
                        {"s": shas},
                    )
                ).scalars()
            )
            for sha in shas:
                if sha not in held:
                    await self._blobs.delete(sha)
        return len(gone)

    async def delete_run(self, ctx: SessionContext, run_id: str) -> int:
        return await self._drop(ctx, "run_id = CAST(:run AS uuid)", {"run": run_id})

    async def stitch(self, ctx: SessionContext, run_id: str) -> bool:
        """The run's frames as its video, then only a few stills kept. False when there
        is nothing to stitch, no ffmpeg, or the encode failed (the frames stay then)."""
        rows = [r for r in await self.listing(ctx, run_id) if r["kind"] == "frame"]
        if len(rows) < 2 or not media.ffmpeg_available():
            return False
        jpegs = [await self.get(ctx, run_id, "frame", r["n"]) for r in rows]
        try:
            mp4 = await media.frames_to_mp4([j for j in jpegs if j], fps=VIDEO_FPS)
        except media.TranscodeError as exc:
            log.warning("minecraft.timelapse_stitch_failed", run_id=run_id, error=str(exc))
            return False
        await self.add(ctx, run_id, "video", 0, mp4)
        keep = stills([r["n"] for r in rows])
        await self._drop(
            ctx,
            "run_id = CAST(:run AS uuid) AND kind = 'frame' AND NOT (n = ANY(:keep))",
            {"run": run_id, "keep": sorted(keep)},
        )
        return True

    async def sweep(
        self, ctx: SessionContext, runs_kept: int = RUNS_KEPT, bytes_kept: int = BYTES_KEPT
    ) -> int:
        """Keep the newest `runs_kept` recorded goals' media, then drop the oldest of those
        until all of it is under `bytes_kept`. Returns the rows dropped."""
        _owner_only(ctx)
        async with scoped_session(self._maker, ctx) as s:
            runs = (
                await s.execute(
                    text(
                        "SELECT run_id::text AS run, sum(bytes) AS total, max(at) AS last"
                        " FROM app.bot_media GROUP BY run_id ORDER BY last DESC"
                    )
                )
            ).all()
        drop: list[str] = [r.run for r in runs[runs_kept:]]
        kept = runs[:runs_kept]
        total = sum(int(r.total) for r in kept)
        for r in reversed(kept):
            if total <= bytes_kept:
                break
            drop.append(r.run)
            total -= int(r.total)
        dropped = 0
        for run in drop:
            dropped += await self.delete_run(ctx, run)
        await self.collect_orphans(ctx)
        return dropped

    async def collect_orphans(self, ctx: SessionContext, now: float | None = None) -> int:
        """Delete the namespace's blobs that no row names and that are past `ORPHAN_AGE_S`:
        a goal's chat deleted, or its retention lapsed, takes its rows with it but not its
        files. Only this namespace's, which no other feature can name."""
        # Rows another principal cannot see would read as none, and every file as garbage.
        _owner_only(ctx)
        now = time.time() if now is None else now
        files = await asyncio.to_thread(self._blobs.digests)
        old = [sha for sha, at in files if now - at > ORPHAN_AGE_S]
        if not old:
            return 0
        gone = 0
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(_LOCK_SQL, {"k": _BLOB_LOCK})
            held = set(
                (
                    await s.execute(
                        text("SELECT DISTINCT sha256 FROM app.bot_media WHERE sha256 = ANY(:s)"),
                        {"s": old},
                    )
                ).scalars()
            )
            for sha in old:
                if sha not in held:
                    await self._blobs.delete(sha)
                    gone += 1
        return gone


def _owner_only(ctx: SessionContext) -> None:
    if ctx.principal_kind != "owner":
        raise PermissionError("only the owner sweeps the bot's media")


@dataclass
class Recorder:
    """One goal's frames, taken beside its turn. `label()` says what the goal is doing,
    `elapsed()` how long it has run; `poke()` asks for a frame now (after a verb)."""

    settings: Any
    store: Media
    ctx: SessionContext
    run_id: str
    label: Callable[[], str]
    elapsed: Callable[[], float]
    atlas_blobs: BlobStore | None = None
    every_s: float = EVERY_S_DEFAULT

    def __post_init__(self) -> None:
        self.n = 0
        self._poked = asyncio.Event()

    def poke(self) -> None:
        self._poked.set()

    async def frame(self) -> bool:
        """One frame, or none when the camera is busy, the bot can't look, or the goal has
        its 240. Never raises for a frame it couldn't take."""
        if self.n >= FRAMES_MAX:
            return False
        line = f"{clock_text(self.elapsed())}  {self.label() or 'thinking'}"
        try:
            view = await mc_bot.look(self.settings)
            atlas = (
                await textures.atlas(self.settings, self.atlas_blobs)
                if self.atlas_blobs is not None
                else None
            )
            jpeg = await mc_bot.picture(view, "chase", "JPEG", atlas)
            jpeg = await asyncio.to_thread(caption, jpeg, line)
            await self.store.add(self.ctx, self.run_id, "frame", self.n, jpeg)
        except Exception as exc:  # noqa: BLE001 — a lost frame never stops the goal
            log.info("minecraft.timelapse_frame_skipped", run_id=self.run_id, why=str(exc))
            return False
        self.n += 1
        return True

    async def run(self) -> None:
        """Frames until canceled: one at the start, then every `every_s`, or sooner when
        poked."""
        while True:
            # Cleared first: a verb that ends while this frame is taken still gets its own.
            self._poked.clear()
            await self.frame()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._poked.wait(), self.every_s)
