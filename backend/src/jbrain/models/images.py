"""Image-gen ORM + repo (Wave G1, migration 0077). `generated_images` is an owner-only
chat-artifact table (mirrors `wiki_*`): one immutable row per generation/edit recording the
result blob, the resolved seed/dims (for repeatability), and — for edits — the source blob.

`GeneratedImageRepo` takes the caller's already-RLS-scoped `AsyncSession` directly (the
handler owns the session/transaction), so the owner-only firewall is Postgres', not these
methods'. It deliberately does NOT import the image_gen package — the model row is pure
metadata, decoupled from the ComfyUI client.
"""

import uuid
from datetime import datetime
from typing import Any
from typing import cast as type_cast

from sqlalchemy import (
    BigInteger,
    CursorResult,
    DateTime,
    Integer,
    Text,
    cast,
    delete,
    false,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.agent import AgentSession
from jbrain.models.core import Base


class GeneratedImage(Base):
    """One generated (or edited) image — a chat artifact, never a note/RAG source. `seed` is the
    resolved value (a random seed is recorded so a result is reproducible); `source_sha256` is
    the input blob for an edit and NULL for a fresh generation."""

    __tablename__ = "generated_images"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    blob_sha256: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)  # 'generate' | 'edit'
    # Where the pixels came from: NULL = a real generation/edit; 'ffmpeg' = a video frame
    # grabbed at a timestamp; 'web_fetch' = an image fetched from a URL (migration 0139).
    # Descriptive, not behavior-bearing (that is `kind`) — the gallery hides non-NULL rows,
    # while resolution by id ignores it so the in-chat tools reach any chat image.
    provenance: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text)
    source_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    steps: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The chat session whose turn stored it (migration 0334), so a child's reads can be held to
    # what jerv's crew made. NULL on older rows and on paths that don't stamp it: never
    # crew-made.
    agent_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # Which of the owner's LAN cameras a `camera` still came from (migration 0354): its
    # settings id, so the still links to the camera rather than naming it only in `prompt`.
    camera_id: Mapped[str | None] = mapped_column(Text, nullable=True)


class GeneratedImageRepo:
    """Persists/reads generated-image rows on a caller-supplied RLS-scoped session.

    `hidden_models` makes a reader that cannot see rows those models made: the agents' copy
    (main.py) hides the retired NSFW klein's renders (catalog `RETIRED_HIDDEN_IDS`), so no tool
    can show, edit, analyze or compose one, whatever id it is handed. Such a row reads as
    missing."""

    def __init__(self, *, hidden_models: frozenset[str] = frozenset()) -> None:
        self._hidden = hidden_models

    def _visible(self, row: GeneratedImage | None) -> GeneratedImage | None:
        return None if row is None or row.model in self._hidden else row

    async def insert(
        self,
        session: AsyncSession,
        *,
        blob_sha256: str,
        kind: str,
        model: str,
        prompt: str,
        source_sha256: str | None,
        width: int,
        height: int,
        steps: int,
        seed: int,
        provenance: str | None = None,
        agent_session_id: str | None = None,
        camera_id: str | None = None,
    ) -> GeneratedImage:
        row = GeneratedImage(
            agent_session_id=uuid.UUID(agent_session_id) if agent_session_id else None,
            camera_id=camera_id,
            blob_sha256=blob_sha256,
            kind=kind,
            model=model,
            prompt=prompt,
            source_sha256=source_sha256,
            width=width,
            height=height,
            steps=steps,
            seed=seed,
            provenance=provenance,
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return row

    async def get(self, session: AsyncSession, image_id: str) -> GeneratedImage | None:
        try:
            key = uuid.UUID(image_id)
        except (ValueError, AttributeError):
            return None
        return self._visible(
            (
                await session.execute(select(GeneratedImage).where(GeneratedImage.id == key))
            ).scalar_one_or_none()
        )

    async def get_by_prefix(self, session: AsyncSession, prefix: str) -> GeneratedImage | None:
        """The one row whose id starts with `prefix`, or None when none or several do. A
        model copies a 36-character id badly but its first 8 characters reliably, so the
        image tools accept that short form; ambiguity is a miss, never a guess. RLS-scoped
        like `get`. The caller passes hex and dashes only, so LIKE needs no escaping."""
        rows = await session.execute(
            select(GeneratedImage).where(cast(GeneratedImage.id, Text).like(f"{prefix}%")).limit(2)
        )
        found = list(rows.scalars().all())
        return self._visible(found[0]) if len(found) == 1 else None

    async def get_in_crew(
        self,
        session: AsyncSession,
        image_id: str,
        *,
        chat: uuid.UUID,
        granted: frozenset[uuid.UUID],
    ) -> GeneratedImage | None:
        """The row `image_id` (a full id or a unique prefix) names, only if a child session of
        `chat` stored it or jerv handed it over (`granted`): what a web-steered child may read
        (BUILDER_AGENTS_PLAN.md §4.3). Anything else reads as missing, as a foreign id does."""
        children = select(AgentSession.id).where(AgentSession.parent_session_id == chat)
        reach = or_(
            GeneratedImage.agent_session_id.in_(children),
            GeneratedImage.id.in_(granted) if granted else false(),
        )
        try:
            match = GeneratedImage.id == uuid.UUID(image_id)
        except (ValueError, AttributeError):
            match = cast(GeneratedImage.id, Text).like(f"{image_id}%")
        rows = await session.execute(select(GeneratedImage).where(match, reach).limit(2))
        found = list(rows.scalars().all())
        return self._visible(found[0]) if len(found) == 1 else None

    async def list(self, session: AsyncSession, *, limit: int) -> list[GeneratedImage]:
        """The owner's GENERATED rows newest-first (the gallery). RLS-scoped: an owner session
        sees its own artifacts, a non-owner session sees none (the owner-only firewall does the
        hiding, not this query). Provenanced rows (a video frame, a fetched web image) are
        excluded — they are transient chat images the owner didn't render, not gallery pieces;
        `get(id)` still resolves them so the in-chat tools reach any chat image by id."""
        rows = await session.execute(
            select(GeneratedImage)
            .where(GeneratedImage.provenance.is_(None))
            .where(GeneratedImage.model.not_in(self._hidden) if self._hidden else true())
            .order_by(GeneratedImage.created_at.desc())
            .limit(limit)
        )
        return list(rows.scalars().all())

    async def delete(self, session: AsyncSession, image_id: str) -> bool:
        """Delete the owner's row by id, returning whether one was removed. RLS-scoped: a
        foreign/missing id matches nothing, so a non-owner can't delete (and gets no oracle).
        The blob is intentionally NOT touched — blobs are content-addressed/keep-all and may be
        shared by another row's result or an edit's source, so there is no BlobStore.delete."""
        try:
            key = uuid.UUID(image_id)
        except (ValueError, AttributeError):
            return False
        result = await session.execute(delete(GeneratedImage).where(GeneratedImage.id == key))
        return (type_cast("CursorResult[Any]", result).rowcount or 0) > 0
