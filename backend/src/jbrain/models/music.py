"""Generated music ORM + repo (migrations 0301, 0304). `generated_music` is owner-only, like
`generated_images`: one immutable row per track the Music launcher renders, recording the
result blob and the musical frame it was asked for (tags, length, BPM, key, metre, seed, and
the lyrics, blank for an instrumental, with their language) so a track can be rendered again.

`GeneratedMusicRepo` takes the caller's already-RLS-scoped session, so the owner-only firewall
is Postgres', not these methods'.
"""

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import (
    BigInteger,
    CursorResult,
    DateTime,
    Float,
    Integer,
    Text,
    delete,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.core import Base


class GeneratedMusic(Base):
    """One rendered track: never a note or a RAG source. `seed` is the resolved value."""

    __tablename__ = "generated_music"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    blob_sha256: Mapped[str] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text)
    duration_s: Mapped[float] = mapped_column(Float)
    bpm: Mapped[int] = mapped_column(Integer)
    keyscale: Mapped[str] = mapped_column(Text)
    timesignature: Mapped[str] = mapped_column(Text)
    steps: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(BigInteger)
    render_seconds: Mapped[float] = mapped_column(Float)
    lyrics: Mapped[str] = mapped_column(Text, server_default="")
    language: Mapped[str] = mapped_column(Text, server_default="en")
    # A loop cut by make_loop (migration 0305): its whole bars, and the track it came from.
    loop_bars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GeneratedMusicRepo:
    """Persists and reads generated-music rows on a caller-supplied RLS-scoped session."""

    async def insert(
        self,
        session: AsyncSession,
        *,
        blob_sha256: str,
        media_type: str,
        model: str,
        prompt: str,
        duration_s: float,
        bpm: int,
        keyscale: str,
        timesignature: str,
        steps: int,
        seed: int,
        render_seconds: float,
        lyrics: str = "",
        language: str = "en",
        loop_bars: int | None = None,
        source_id: uuid.UUID | None = None,
    ) -> GeneratedMusic:
        row = GeneratedMusic(
            blob_sha256=blob_sha256,
            media_type=media_type,
            model=model,
            prompt=prompt,
            duration_s=duration_s,
            bpm=bpm,
            keyscale=keyscale,
            timesignature=timesignature,
            steps=steps,
            seed=seed,
            render_seconds=render_seconds,
            lyrics=lyrics,
            language=language,
            loop_bars=loop_bars,
            source_id=source_id,
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return row

    async def get(self, session: AsyncSession, music_id: str) -> GeneratedMusic | None:
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return None
        return (
            await session.execute(select(GeneratedMusic).where(GeneratedMusic.id == key))
        ).scalar_one_or_none()

    async def list(self, session: AsyncSession, *, limit: int) -> list[GeneratedMusic]:
        """The owner's tracks newest-first; a non-owner session sees none (RLS)."""
        rows = await session.execute(
            select(GeneratedMusic).order_by(GeneratedMusic.created_at.desc()).limit(limit)
        )
        return list(rows.scalars().all())

    async def delete(self, session: AsyncSession, music_id: str) -> bool:
        """Delete one row by id. The blob stays: blobs are content-addressed and keep-all."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return False
        result = await session.execute(delete(GeneratedMusic).where(GeneratedMusic.id == key))
        return (cast("CursorResult[Any]", result).rowcount or 0) > 0
