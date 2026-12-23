"""HTML video ORM + repos (migrations 0309, 0310 and 0314, docs/plans/HTML_VIDEO_PLAN.md §6).

- `GeneratedVideo`: one render, written while it runs so a restart can find it. What was asked
  for is fixed; only the render outcome and the title take an UPDATE (a column-level grant).
- `VideoAssets`: a chat's asset manifest. Immutable: a new manifest is a new row, so a video's
  `manifest_id` always names the exact assets it was made from.
- `VideoDraft`: a draft page under revision, with the round counter that bounds the loop.

Every repo method takes the caller's already-RLS-scoped session, so the owner-only firewall is
Postgres', not these methods'.
"""

from __future__ import annotations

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
    false,
    func,
    or_,
    select,
    update,
)
from sqlalchemy import cast as sa_cast
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.agent import AgentSession
from jbrain.models.core import Base


def _key(value: str | uuid.UUID) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return None


class GeneratedVideo(Base):
    __tablename__ = "generated_videos"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(Text, server_default="")
    html_sha256: Mapped[str] = mapped_column(Text)
    manifest_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    recipe: Mapped[str | None] = mapped_column(Text, nullable=True)
    blob_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    poster_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The render's own file when the sidecar re-encoded `blob_sha256` to stream: the download.
    source_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    fps: Mapped[int] = mapped_column(Integer)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    quality: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="rendering")
    progress: Mapped[float] = mapped_column(Float, server_default="0")
    frames_done: Mapped[int] = mapped_column(Integer, server_default="0")
    frames_total: Mapped[int] = mapped_column(Integer, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sidecar_job_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The finished render's loudness against the mix's target (`video.mix.audio_check`).
    audio_check: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VideoAssets(Base):
    __tablename__ = "video_assets"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class VideoDraft(Base):
    __tablename__ = "video_drafts"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    html_sha256: Mapped[str] = mapped_column(Text)
    manifest_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    rounds: Mapped[int] = mapped_column(Integer, server_default="0")
    # 'check' (check_video's new page) or 'read' (read_video's copy of a rendered one).
    origin: Mapped[str] = mapped_column(Text, server_default="check")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


async def _refetch(session: AsyncSession, model: Any, key: uuid.UUID) -> Any:
    row = (await session.execute(select(model).where(model.id == key))).scalar_one_or_none()
    if row is not None:
        await session.refresh(row)
    return row


class GeneratedVideoRepo:
    async def insert(
        self,
        session: AsyncSession,
        *,
        html_sha256: str,
        width: int,
        height: int,
        fps: int,
        quality: str,
        agent_session_id: uuid.UUID | None = None,
        manifest_id: uuid.UUID | None = None,
        title: str = "",
        recipe: str | None = None,
    ) -> GeneratedVideo:
        row = GeneratedVideo(
            agent_session_id=agent_session_id,
            html_sha256=html_sha256,
            manifest_id=manifest_id,
            width=width,
            height=height,
            fps=fps,
            quality=quality,
            title=title,
            recipe=recipe,
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return row

    async def get(self, session: AsyncSession, video_id: str | uuid.UUID) -> GeneratedVideo | None:
        key = _key(video_id)
        if key is None:
            return None
        return (
            await session.execute(select(GeneratedVideo).where(GeneratedVideo.id == key))
        ).scalar_one_or_none()

    async def get_by_prefix(self, session: AsyncSession, prefix: str) -> GeneratedVideo | None:
        """The one row whose id starts with `prefix`, or None when none or several do
        (`GeneratedImageRepo.get_by_prefix`: a model copies 8 characters of an id reliably, 36
        badly). The caller passes hex and dashes only, so LIKE needs no escaping."""
        rows = await session.execute(
            select(GeneratedVideo)
            .where(sa_cast(GeneratedVideo.id, Text).like(f"{prefix}%"))
            .limit(2)
        )
        found = list(rows.scalars().all())
        return found[0] if len(found) == 1 else None

    async def get_in_crew(
        self,
        session: AsyncSession,
        video_id: str,
        *,
        chat: uuid.UUID,
        granted: frozenset[uuid.UUID],
    ) -> GeneratedVideo | None:
        """The row `video_id` (a full id or a unique prefix) names, only if a child session of
        `chat` made it or jerv handed it over (`granted`): what a web-steered child may read
        (`GeneratedImageRepo.get_in_crew`). Anything else reads as missing."""
        children = select(AgentSession.id).where(AgentSession.parent_session_id == chat)
        reach = or_(
            GeneratedVideo.agent_session_id.in_(children),
            GeneratedVideo.id.in_(granted) if granted else false(),
        )
        try:
            match = GeneratedVideo.id == uuid.UUID(video_id)
        except (ValueError, AttributeError):
            match = sa_cast(GeneratedVideo.id, Text).like(f"{video_id}%")
        rows = await session.execute(select(GeneratedVideo).where(match, reach).limit(2))
        found = list(rows.scalars().all())
        return found[0] if len(found) == 1 else None

    async def recent(self, session: AsyncSession, *, limit: int) -> list[GeneratedVideo]:
        rows = await session.execute(
            select(GeneratedVideo).order_by(GeneratedVideo.created_at.desc()).limit(limit)
        )
        return list(rows.scalars().all())

    async def in_chat(
        self, session: AsyncSession, agent_session_id: uuid.UUID, *, limit: int
    ) -> list[GeneratedVideo]:
        """The chat's videos, newest first."""
        rows = await session.execute(
            select(GeneratedVideo)
            .where(GeneratedVideo.agent_session_id == agent_session_id)
            .order_by(GeneratedVideo.created_at.desc(), GeneratedVideo.id.desc())
            .limit(limit)
        )
        return list(rows.scalars().all())

    async def rendering(self, session: AsyncSession) -> list[GeneratedVideo]:
        rows = await session.execute(
            select(GeneratedVideo)
            .where(GeneratedVideo.status == "rendering")
            .order_by(GeneratedVideo.created_at)
        )
        return list(rows.scalars().all())

    async def update_outcome(
        self, session: AsyncSession, video_id: str | uuid.UUID, **values: object
    ) -> GeneratedVideo | None:
        """Set render-outcome columns (the grant refuses anything else). The row as it now
        stands, or None for an id the session cannot see."""
        key = _key(video_id)
        if key is None:
            return None
        if values:
            await session.execute(
                update(GeneratedVideo)
                .where(GeneratedVideo.id == key)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
        return cast("GeneratedVideo | None", await _refetch(session, GeneratedVideo, key))

    async def rendering_for_update(
        self, session: AsyncSession, video_id: uuid.UUID
    ) -> GeneratedVideo | None:
        """The row, locked for this transaction, while it still reads `rendering`."""
        found = await session.execute(
            select(GeneratedVideo)
            .where(GeneratedVideo.id == video_id, GeneratedVideo.status == "rendering")
            .with_for_update()
        )
        return found.scalar_one_or_none()

    async def fail_rendering(
        self, session: AsyncSession, video_id: uuid.UUID, *, error: str, at: datetime
    ) -> bool:
        """Mark a render failed only while it still reads `rendering`: a render that finished
        in the same moment keeps its video. True when this write ended it."""
        result = await session.execute(
            update(GeneratedVideo)
            .where(GeneratedVideo.id == video_id, GeneratedVideo.status == "rendering")
            .values(status="failed", error=error[:500], finished_at=at)
            .execution_options(synchronize_session=False)
        )
        return (cast("CursorResult[Any]", result).rowcount or 0) > 0

    async def holds_blob(self, session: AsyncSession, sha256: str) -> bool:
        """Whether any video the session can see still plays these bytes: two renders of one
        page can come out byte-identical."""
        found = await session.execute(
            select(GeneratedVideo.id).where(GeneratedVideo.blob_sha256 == sha256).limit(1)
        )
        return found.first() is not None

    async def delete(self, session: AsyncSession, video_id: str | uuid.UUID) -> bool:
        """The row only; the blobs stay (content-addressed and keep-all)."""
        key = _key(video_id)
        if key is None:
            return False
        result = await session.execute(delete(GeneratedVideo).where(GeneratedVideo.id == key))
        return (cast("CursorResult[Any]", result).rowcount or 0) > 0


class VideoAssetsRepo:
    async def save(
        self, session: AsyncSession, agent_session_id: uuid.UUID, manifest: dict[str, Any]
    ) -> VideoAssets:
        row = VideoAssets(agent_session_id=agent_session_id, manifest=manifest)
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return row

    async def get(self, session: AsyncSession, manifest_id: str | uuid.UUID) -> VideoAssets | None:
        key = _key(manifest_id)
        if key is None:
            return None
        return (
            await session.execute(select(VideoAssets).where(VideoAssets.id == key))
        ).scalar_one_or_none()

    async def latest(
        self, session: AsyncSession, agent_session_id: uuid.UUID
    ) -> VideoAssets | None:
        """The chat's current manifest: its newest."""
        return (
            await session.execute(
                select(VideoAssets)
                .where(VideoAssets.agent_session_id == agent_session_id)
                .order_by(VideoAssets.created_at.desc(), VideoAssets.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()


class VideoDraftRepo:
    async def create(
        self,
        session: AsyncSession,
        *,
        agent_session_id: uuid.UUID,
        html_sha256: str,
        manifest_id: uuid.UUID | None = None,
        origin: str = "check",
    ) -> VideoDraft:
        row = VideoDraft(
            agent_session_id=agent_session_id,
            html_sha256=html_sha256,
            manifest_id=manifest_id,
            origin=origin,
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return row

    async def get(
        self, session: AsyncSession, draft_id: str | uuid.UUID, *, agent_session_id: uuid.UUID
    ) -> VideoDraft | None:
        """A draft by id, and only if it is that chat's: the chat is required, so one chat's
        tool can never revise another chat's page by guessing its id."""
        key = _key(draft_id)
        if key is None:
            return None
        return (
            await session.execute(
                select(VideoDraft).where(
                    VideoDraft.id == key, VideoDraft.agent_session_id == agent_session_id
                )
            )
        ).scalar_one_or_none()

    async def revise(
        self,
        session: AsyncSession,
        draft_id: str | uuid.UUID,
        *,
        agent_session_id: uuid.UUID,
        html_sha256: str,
        manifest_id: uuid.UUID | None = None,
    ) -> VideoDraft | None:
        """Point the chat's draft at its revised page and count the round, in one statement so
        two revisions never count as one. None when the draft is not this chat's."""
        key = _key(draft_id)
        if key is None:
            return None
        values: dict[str, object] = {
            "html_sha256": html_sha256,
            "rounds": VideoDraft.rounds + 1,
            "updated_at": func.now(),
        }
        if manifest_id is not None:
            values["manifest_id"] = manifest_id
        await session.execute(
            update(VideoDraft)
            .where(VideoDraft.id == key, VideoDraft.agent_session_id == agent_session_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        row = await self.get(session, key, agent_session_id=agent_session_id)
        if row is not None:
            await session.refresh(row)
        return row

    async def in_chat(
        self, session: AsyncSession, agent_session_id: uuid.UUID, *, limit: int
    ) -> list[VideoDraft]:
        """The chat's pages, the one last checked or revised first."""
        rows = await session.execute(
            select(VideoDraft)
            .where(VideoDraft.agent_session_id == agent_session_id)
            .order_by(VideoDraft.updated_at.desc(), VideoDraft.id.desc())
            .limit(limit)
        )
        return list(rows.scalars().all())
