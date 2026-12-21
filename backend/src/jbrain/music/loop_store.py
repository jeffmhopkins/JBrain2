"""Cut a stored track into a seamless loop and store the loop as its own row: the one path
jerv's `make_loop` and the Music screen's Make loop both take (docs/plans/MUSIC_GEN_PLAN.md).

The cut is numpy work, so it runs off the event loop. Bytes go through the `BlobStore`
(rule 2); the insert runs on the caller's RLS-scoped session (rule 3). No LLM call."""

from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music import loop as looper
from jbrain.storage import BlobStore


def cut(data: bytes, bpm: int, beats: int, bars: int | None) -> tuple[looper.Loop, bytes]:
    audio, rate = looper.decode(data)
    made = looper.make_loop(audio, rate, bpm=bpm, beats_per_bar=beats, bars=bars)
    return made, looper.encode_flac(made.audio, made.rate)


async def store_loop(
    source: GeneratedMusic,
    bars: int | None,
    *,
    ctx: SessionContext,
    blob_store: BlobStore,
    repo: GeneratedMusicRepo,
    maker: async_sessionmaker[AsyncSession],
    in_library: bool = True,
    agent_session_id: str | None = None,
) -> tuple[GeneratedMusic, looper.Loop]:
    """The stored loop row and the cut it came from; `in_library` False keeps a chat loop out
    of the Music library until the owner adds it, and `agent_session_id` (the chat session that
    asked) makes a builder's loop its crew's. Raises `FileNotFoundError` when the
    track's audio is gone and `looper.LoopError` when it can't be looped as asked."""
    audio = await blob_store.get(source.blob_sha256)
    made, flac = await asyncio.to_thread(cut, audio, source.bpm, int(source.timesignature), bars)
    sha = await blob_store.put(flac)
    async with scoped_session(maker, ctx) as session:
        row = await repo.insert(
            session,
            blob_sha256=sha,
            media_type=looper.LOOP_MEDIA_TYPE,
            model=source.model,
            prompt=source.prompt,
            duration_s=round(made.seconds, 3),
            bpm=source.bpm,
            keyscale=source.keyscale,
            timesignature=source.timesignature,
            steps=source.steps,
            seed=source.seed,
            render_seconds=source.render_seconds,
            lyrics=source.lyrics,
            language=source.language,
            loop_bars=made.bars,
            source_id=source.id,
            in_library=in_library,
            # The loop is the same song: it carries its name, and the screen marks it a loop.
            title=source.title or "",
            agent_session_id=agent_session_id,
        )
    return row, made
