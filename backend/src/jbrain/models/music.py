"""Generated music ORM + repo (migrations 0301, 0304, 0305, 0306, 0307, 0313, 0326, 0327, 0328).
`generated_music` is owner-only, like `generated_images`: one row per track the Music launcher
or jerv renders, recording the result blob and the musical frame it was asked for (tags,
length, BPM, key, metre, seed, and the lyrics, blank for an instrumental, with their language)
so a track can be rendered again. That record is immutable; only the library's own columns
(name, star, tags, whether the library lists it, its cover) and the lyric check take an UPDATE,
and the grant is column-level to keep it so.

`GeneratedMusicRepo` takes the caller's already-RLS-scoped session, so the owner-only firewall
is Postgres', not these methods'.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import (
    BigInteger,
    Boolean,
    CursorResult,
    DateTime,
    Float,
    Integer,
    Text,
    delete,
    false,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy import cast as sa_cast
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.agent import AgentSession
from jbrain.models.core import Base

# How many links a version family walks each way: far past any real chain of edits.
_FAMILY_DEPTH = 64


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
    # The chat session whose turn stored it (migration 0334): a child's by-id reads reach only
    # what jerv's crew made (BUILDER_AGENTS_PLAN.md §4.3). Stamped by the render tools in B4;
    # NULL is never crew-made.
    agent_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lyrics: Mapped[str] = mapped_column(Text, server_default="")
    language: Mapped[str] = mapped_column(Text, server_default="en")
    # A loop cut by make_loop (migration 0305): its whole bars, and the track it came from.
    loop_bars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # The library's own columns (migration 0306), the only ones the app may UPDATE.
    title: Mapped[str] = mapped_column(Text, server_default="")
    starred: Mapped[bool] = mapped_column(Boolean, server_default="false")
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    in_library: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # The owner's on-demand cover art (migration 0307), a PNG blob; None until one is made.
    cover_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What a sung track was heard to sing (migration 0313, music/lyric_check.py); None until
    # a check runs.
    lyric_check: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # YuE2's (migration 0326), insert-only and NULL for ACE-Step: Gufo's `complete` or
    # `truncated`, and the ABC score the song was planned from.
    finish: Mapped[str | None] = mapped_column(Text, nullable=True)
    score_abc: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A part-redo's re-rendered stretch in seconds (migration 0328), insert-only; NULL when the
    # whole song was rendered.
    window_start_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    window_end_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Each stem's blobs once the track is split (migration 0327, music/stems.py):
    # {"vocals": {"flac": sha, "mp3": sha}, ...}; None until then.
    stems: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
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
        in_library: bool = True,
        title: str = "",
        finish: str | None = None,
        score_abc: str | None = None,
        window: tuple[float, float] | None = None,
        agent_session_id: str | None = None,
        row_id: uuid.UUID | None = None,
    ) -> GeneratedMusic:
        row = GeneratedMusic(
            # A chat render names its row before it starts, so its card can follow it.
            id=row_id or uuid.uuid4(),
            agent_session_id=uuid.UUID(agent_session_id) if agent_session_id else None,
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
            in_library=in_library,
            title=title,
            finish=finish,
            score_abc=score_abc,
            window_start_s=window[0] if window else None,
            window_end_s=window[1] if window else None,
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

    async def get_by_prefix(self, session: AsyncSession, prefix: str) -> GeneratedMusic | None:
        """The one row whose id starts with `prefix`, or None when none or several do
        (`GeneratedImageRepo.get_by_prefix`: a model copies 8 characters of an id reliably, 36
        badly). The caller passes hex and dashes only, so LIKE needs no escaping."""
        rows = await session.execute(
            select(GeneratedMusic)
            .where(sa_cast(GeneratedMusic.id, Text).like(f"{prefix}%"))
            .limit(2)
        )
        found = list(rows.scalars().all())
        return found[0] if len(found) == 1 else None

    async def get_in_crew(
        self,
        session: AsyncSession,
        music_id: str,
        *,
        chat: uuid.UUID,
        granted: frozenset[uuid.UUID],
    ) -> GeneratedMusic | None:
        """The track `music_id` (a full id or a unique prefix) names, only if a child session
        of `chat` stored it or jerv handed it over (`granted`): what a web-steered builder may
        remix or loop (BUILDER_AGENTS_PLAN.md §4.3). Anything else reads as missing."""
        children = select(AgentSession.id).where(AgentSession.parent_session_id == chat)
        reach = or_(
            GeneratedMusic.agent_session_id.in_(children),
            GeneratedMusic.id.in_(granted) if granted else false(),
        )
        try:
            match = GeneratedMusic.id == uuid.UUID(music_id)
        except (ValueError, AttributeError):
            match = sa_cast(GeneratedMusic.id, Text).like(f"{music_id}%")
        rows = await session.execute(select(GeneratedMusic).where(match, reach).limit(2))
        found = list(rows.scalars().all())
        return found[0] if len(found) == 1 else None

    async def find_by_title(
        self, session: AsyncSession, title: str, *, limit: int = 6
    ) -> list[GeneratedMusic]:
        """The owner's songs named `title`, newest first: the exact names (case aside) when
        any song has it, else the names that contain it. jerv is told a song's name ("remove
        the drums from Saturday Morning"), not its id, when it was made on the Music screen.
        Chat tracks not filed in the library count too: they are the owner's as much."""
        words = title.strip().lower()
        if not words:
            return []
        name = func.lower(GeneratedMusic.title)
        base = select(GeneratedMusic).order_by(GeneratedMusic.created_at.desc()).limit(limit)
        exact = list((await session.execute(base.where(name == words))).scalars().all())
        if exact:
            return exact
        escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = await session.execute(base.where(name.like(f"%{escaped}%", escape="\\")))
        return list(rows.scalars().all())

    async def family(
        self, session: AsyncSession, music_id: str, *, limit: int
    ) -> list[GeneratedMusic]:
        """Every version of a song, oldest first: up the `source_id` links to the oldest one
        still stored, then everything made from it, a loop or a chat take outside the library
        included. Empty for an unknown id. The walk runs on the caller's RLS-scoped session,
        so a non-owner reaches no row and so no lineage. A deleted version cuts the chain: what
        was made from it heads a family of its own."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return []
        ids = (
            await session.execute(
                text(
                    """
                    WITH RECURSIVE up AS (
                        SELECT id, source_id, 0 AS depth
                        FROM app.generated_music WHERE id = :id
                        UNION ALL
                        SELECT g.id, g.source_id, up.depth + 1
                        FROM app.generated_music g JOIN up ON g.id = up.source_id
                        WHERE up.depth < :depth
                    ),
                    root AS (SELECT id FROM up ORDER BY depth DESC LIMIT 1),
                    down AS (
                        SELECT id, 0 AS depth FROM root
                        UNION ALL
                        SELECT g.id, down.depth + 1
                        FROM app.generated_music g JOIN down ON g.source_id = down.id
                        WHERE down.depth < :depth
                    )
                    SELECT id FROM down
                    """
                ),
                # Ids are minted at insert, so a chain can't loop; the cap only bounds the walk.
                {"id": key, "depth": _FAMILY_DEPTH},
            )
        ).scalars()
        # Past the cap, the asked-for version and the newest are kept: the page's own row is
        # always there to compare against.
        rows = await session.execute(
            select(GeneratedMusic)
            .where(GeneratedMusic.id.in_(list(ids)))
            .order_by((GeneratedMusic.id == key).desc(), GeneratedMusic.created_at.desc())
            .limit(limit)
        )
        return sorted(rows.scalars().all(), key=lambda r: (r.created_at, str(r.id)))

    async def list(self, session: AsyncSession, *, limit: int) -> list[GeneratedMusic]:
        """The owner's library newest-first: a chat track not yet added is left out, and a
        non-owner session sees none (RLS)."""
        rows = await session.execute(
            select(GeneratedMusic)
            .where(GeneratedMusic.in_library.is_(True))
            .order_by(GeneratedMusic.created_at.desc())
            .limit(limit)
        )
        return list(rows.scalars().all())

    async def file(
        self,
        session: AsyncSession,
        music_id: str,
        *,
        title: str | None = None,
        starred: bool | None = None,
        tags: Sequence[str] | None = None,
        in_library: bool | None = None,
    ) -> GeneratedMusic | None:
        """Set any of the library's own columns; None leaves one as it is. The updated row, or
        None for an id the session cannot see. Never touches the render record."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return None
        values: dict[str, object] = {
            name: value
            for name, value in (
                ("title", title),
                ("starred", starred),
                ("tags", None if tags is None else [*tags]),
                ("in_library", in_library),
            )
            if value is not None
        }
        if values:
            await session.execute(
                update(GeneratedMusic)
                .where(GeneratedMusic.id == key)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
        row = await self.get(session, music_id)
        if row is not None:
            await session.refresh(row)
        return row

    async def name_if_untitled(
        self, session: AsyncSession, music_id: str, title: str
    ) -> GeneratedMusic | None:
        """Give a track a name only while it has none, in one statement, so a name the owner
        saves meanwhile is never overwritten. The row as it now stands, or None."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return None
        await session.execute(
            update(GeneratedMusic)
            .where(GeneratedMusic.id == key, GeneratedMusic.title == "")
            .values(title=title)
            .execution_options(synchronize_session=False)
        )
        row = await self.get(session, music_id)
        if row is not None:
            await session.refresh(row)
        return row

    async def set_cover(
        self, session: AsyncSession, music_id: str, sha256: str
    ) -> GeneratedMusic | None:
        """Point a track at a new cover; the last one's blob stays (keep-all)."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return None
        await session.execute(
            update(GeneratedMusic)
            .where(GeneratedMusic.id == key)
            .values(cover_sha256=sha256)
            .execution_options(synchronize_session=False)
        )
        row = await self.get(session, music_id)
        if row is not None:
            await session.refresh(row)
        return row

    async def set_lyric_check(
        self, session: AsyncSession, music_id: str, result: dict[str, Any]
    ) -> GeneratedMusic | None:
        """Store a lyric check's result, replacing any earlier one."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return None
        await session.execute(
            update(GeneratedMusic)
            .where(GeneratedMusic.id == key)
            .values(lyric_check=result)
            .execution_options(synchronize_session=False)
        )
        row = await self.get(session, music_id)
        if row is not None:
            await session.refresh(row)
        return row

    async def set_stems(
        self, session: AsyncSession, music_id: str, stems: dict[str, Any]
    ) -> GeneratedMusic | None:
        """Store a track's stems once it is split."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return None
        await session.execute(
            update(GeneratedMusic)
            .where(GeneratedMusic.id == key)
            .values(stems=stems)
            .execution_options(synchronize_session=False)
        )
        row = await self.get(session, music_id)
        if row is not None:
            await session.refresh(row)
        return row

    async def holds_blob(self, session: AsyncSession, sha256: str) -> bool:
        """Whether any track the session can see still plays these bytes (a loop never shares
        its source's, but two renders of the same bytes would)."""
        found = await session.execute(
            select(GeneratedMusic.id).where(GeneratedMusic.blob_sha256 == sha256).limit(1)
        )
        return found.first() is not None

    async def delete(self, session: AsyncSession, music_id: str) -> bool:
        """Delete one row by id. The blob stays: blobs are content-addressed and keep-all."""
        try:
            key = uuid.UUID(music_id)
        except (ValueError, AttributeError):
            return False
        result = await session.execute(delete(GeneratedMusic).where(GeneratedMusic.id == key))
        return (cast("CursorResult[Any]", result).rowcount or 0) > 0
