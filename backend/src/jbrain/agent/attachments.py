"""Chat-turn attachments: the files a user attaches to a Full Brain chat turn.

Every query runs on an RLS-scoped session, so the domain firewall is enforced by
Postgres, not by these methods (CLAUDE.md rule 3). Files are pre-uploaded and
referenced by id: a row is linked to the SESSION at upload and bound to the user
`turn_id` only when that turn is recorded (Stage-2 Wave 2).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Text, cast, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.agent import TurnAttachment

# A chat file whose session has no single domain falls back to this shared scope:
# a Jerv/Teacher session (empty scopes) or a multi/all-domain session must not
# stamp its file with one privileged domain (which would over- or under-expose it).
DEFAULT_ATTACHMENT_DOMAIN = "general"

# The media types a chat attachment may carry — the SINGLE source of truth shared by
# the upload endpoint (which rejects anything else with 415) and the LLM-content
# conversion (attachment_content.py), so the two can never drift. Vision-readable
# images, PDFs (rasterized + text-extracted), and the plain-text families the model
# reads inline. Anything not here has no conversion path, so it must not be stored.
ALLOWED_MEDIA_TYPES: frozenset[str] = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "application/pdf",
        "text/plain",
        "text/markdown",
        "text/csv",
        "application/json",
        # Audio: the model can't hear it inline, but its id rides the turn so jerv
        # can pass it to the `transcribe` tool (the local whisper gateway). Present
        # whether or not whisper is configured — the tool, not the upload, is the
        # gate; an unconfigured box simply lacks the tool.
        "audio/wav",
        "audio/x-wav",
        "audio/mpeg",
        "audio/mp4",
        "audio/x-m4a",
        "audio/ogg",
        "audio/webm",
        "audio/flac",
        # Video: like audio, the model can't watch it inline — but its id rides the
        # turn so jerv can pass it to `transcribe`, which sends it to the whisper
        # gateway whose ffmpeg (--convert) extracts the audio track. The player card
        # then plays the video itself. Same gate posture as audio: the tool, not the
        # upload, decides whether transcription is configured.
        "video/mp4",
        "video/quicktime",
        "video/webm",
        "video/x-matroska",
        "video/mpeg",
    }
)


def is_audio_media_type(media_type: str) -> bool:
    return media_type.startswith("audio/")


def is_video_media_type(media_type: str) -> bool:
    return media_type.startswith("video/")


def is_transcribable_media_type(media_type: str) -> bool:
    """Audio or video — both reach the whisper gateway, which extracts a video's
    audio track via ffmpeg before transcribing."""
    return is_audio_media_type(media_type) or is_video_media_type(media_type)


def is_allowed_media_type(media_type: str) -> bool:
    """Whether a chat attachment of this media type may be stored. The upload
    endpoint rejects the rest with 415 (an out-of-allowlist file would have no
    conversion path on the chat-send side anyway)."""
    return media_type in ALLOWED_MEDIA_TYPES


def domain_for_session(domain_scopes: Sequence[str]) -> str:
    """The firewall domain a chat attachment is stamped with, from its session's
    scopes (owner decision). EXACTLY ONE scope → that domain (the file inherits the
    session's single firewall). ZERO scopes (Jerv/Teacher, full owner) or MULTIPLE
    scopes → 'general': there is no single domain to inherit, so the file goes to the
    shared scope rather than guessing one. SECURITY-relevant: this domain decides
    which later sessions can read the file via has_domain_scope RLS."""
    return domain_scopes[0] if len(domain_scopes) == 1 else DEFAULT_ATTACHMENT_DOMAIN


def attachment_scopes(session_scopes: Sequence[str]) -> tuple[str, ...]:
    """The RLS scopes a chat attachment is written/read under: the session's own
    scopes PLUS the domain it gets stamped with (domain_for_session). For a SINGLE
    scope this is just that scope unchanged (curator isolation intact — a finance
    session still can't reach a health attachment). For ZERO scopes (Jerv/Teacher) or
    MULTIPLE scopes the file is stamped 'general', so the read/write context must also
    carry 'general' or the INSERT's WITH CHECK fails and the later read misses its own
    file. SECURITY: this only ADDS the stamped domain, never a foreign one."""
    return tuple({*session_scopes, domain_for_session(session_scopes)})


@dataclass(frozen=True)
class AttachmentInfo:
    id: str
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    domain_code: str
    has_extracts: bool = False
    has_description: bool = False
    # Which chat the file was uploaded into, and the message it is bound to (None until
    # that message is recorded): RLS scopes a read by domain, not by chat, so a caller
    # that must keep a file to its own chat checks these.
    session_id: str | None = None
    turn_id: str | None = None
    # Added from the Artifacts tab, not sent: never loaded into the conversation.
    shelved: bool = False
    # The task attachment this is a run's read-only copy of (TASK_ATTACHMENTS_PLAN.md).
    from_task: str | None = None


def _info(a: TurnAttachment) -> AttachmentInfo:
    return AttachmentInfo(
        id=str(a.id),
        filename=a.filename,
        media_type=a.media_type,
        size_bytes=a.size_bytes,
        sha256=a.sha256,
        domain_code=a.domain_code,
        has_extracts=a.has_extracts,
        has_description=a.has_description,
        session_id=str(a.session_id),
        turn_id=str(a.turn_id) if a.turn_id is not None else None,
        shelved=a.shelved,
        from_task=str(a.from_task_attachment) if a.from_task_attachment is not None else None,
    )


class TurnAttachmentRepo:
    """CRUD for chat-turn attachments on RLS-scoped sessions. The endpoint computes
    the file's domain from the session's scopes (domain_for_session) and reads under
    the session's narrowed firewall (agent.session.read_context), so a scoped session
    physically cannot stamp or read an out-of-scope attachment."""

    def __init__(self, maker: async_sessionmaker[AsyncSession], sessions: AgentSessionRepo):
        self._maker = maker
        self._sessions = sessions

    async def session_read_context(
        self, owner_ctx: SessionContext, session_id: str
    ) -> SessionContext | None:
        """The narrowed RLS context a chat attachment is written/read under: the owner
        narrowed to the session's scopes PLUS the stamped domain (attachment_scopes).
        The extra 'general' lets empty/multi-scope (Jerv/Teacher) sessions write and
        read their own attachments; a single-scope session is unchanged. None when the
        session is not visible to `owner_ctx`."""
        info = await self._sessions.get(owner_ctx, session_id)
        if info is None:
            return None
        return read_context(owner_ctx.principal_id, attachment_scopes(info.domain_scopes))

    async def session_write_context(
        self, owner_ctx: SessionContext, session_id: str
    ) -> tuple[SessionContext, str] | None:
        """`session_read_context` plus the domain a new file in this chat is stamped with,
        for a tool that files one (`save_file`) the way the upload endpoint does."""
        info = await self._sessions.get(owner_ctx, session_id)
        if info is None:
            return None
        ctx = read_context(owner_ctx.principal_id, attachment_scopes(info.domain_scopes))
        return ctx, domain_for_session(info.domain_scopes)

    async def add(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        sha256: str,
        filename: str,
        media_type: str,
        size_bytes: int,
        domain_code: str,
        shelved: bool = False,
        from_task: str | None = None,
    ) -> AttachmentInfo:
        async with scoped_session(self._maker, ctx) as session:
            row = TurnAttachment(
                session_id=uuid.UUID(session_id),
                domain_code=domain_code,
                sha256=sha256,
                filename=filename,
                media_type=media_type,
                size_bytes=size_bytes,
                shelved=shelved,
                from_task_attachment=uuid.UUID(from_task) if from_task else None,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return _info(row)

    async def get(self, ctx: SessionContext, attachment_id: str) -> AttachmentInfo | None:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    select(TurnAttachment).where(TurnAttachment.id == attachment_id)
                )
            ).scalar_one_or_none()
            return None if row is None else _info(row)

    async def get_by_prefix(
        self, ctx: SessionContext, session_id: str, prefix: str
    ) -> AttachmentInfo | None:
        """The one attachment of this chat whose id starts with `prefix` (see
        `GeneratedImageRepo.get_by_prefix`), or None when none or several do."""
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                select(TurnAttachment)
                .where(
                    TurnAttachment.session_id == uuid.UUID(session_id),
                    cast(TurnAttachment.id, Text).like(f"{prefix}%"),
                )
                .limit(2)
            )
            found = list(rows.scalars().all())
            return _info(found[0]) if len(found) == 1 else None

    async def analysis(self, ctx: SessionContext, attachment_id: str) -> dict[str, Any] | None:
        """The cached analyze_video result for this attachment, or None on a miss (no
        analysis yet, or the id is out of scope — RLS hides it as a clean miss)."""
        async with scoped_session(self._maker, ctx) as session:
            return (
                await session.execute(
                    select(TurnAttachment.analysis).where(TurnAttachment.id == attachment_id)
                )
            ).scalar_one_or_none()

    async def set_analysis(
        self, ctx: SessionContext, attachment_id: str, analysis: dict[str, Any]
    ) -> None:
        """Cache the analyze_video result on the attachment row. RLS-scoped: a session
        that cannot see the row updates nothing (the WHERE matches nothing)."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(TurnAttachment)
                .where(TurnAttachment.id == attachment_id)
                .values(analysis=analysis, has_extracts=True)
            )

    async def native_clip(self, ctx: SessionContext, attachment_id: str) -> dict[str, Any] | None:
        """The cached inline-clip record for this video, or None on a miss (not yet probed, or
        out of scope — RLS hides it as a clean miss)."""
        async with scoped_session(self._maker, ctx) as session:
            return (
                await session.execute(
                    select(TurnAttachment.native_clip).where(TurnAttachment.id == attachment_id)
                )
            ).scalar_one_or_none()

    async def set_native_clip(
        self, ctx: SessionContext, attachment_id: str, record: dict[str, Any]
    ) -> None:
        """Cache the inline-clip record. RLS-scoped like `set_analysis`."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                update(TurnAttachment)
                .where(TurnAttachment.id == attachment_id)
                .values(native_clip=record)
            )

    async def frame_thumb(
        self, ctx: SessionContext, attachment_id: str, thumb_id: str
    ) -> str | None:
        """The blob sha for a frame thumbnail, only if `thumb_id` is one of THIS
        attachment's analyzed frames (validated under the domain firewall). Returns the
        sha to serve, or None when the attachment/analysis is out of scope/absent or the
        thumb_id isn't a member — so a raw blob is never served by sha (invariant #3)."""
        cached = await self.analysis(ctx, attachment_id)
        if cached is None:
            return None
        frames = cached.get("frames")
        if not isinstance(frames, list):
            return None
        members = {f.get("thumb_id") for f in frames if isinstance(f, dict)}
        return thumb_id if thumb_id in members else None

    async def remove(self, ctx: SessionContext, attachment_id: str) -> str | None:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    select(TurnAttachment).where(TurnAttachment.id == attachment_id)
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            # The blob stays: content-addressed storage may share it; only the link goes.
            await session.delete(row)
            return attachment_id

    async def list_for_session(self, ctx: SessionContext, session_id: str) -> list[AttachmentInfo]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(TurnAttachment)
                        .where(TurnAttachment.session_id == session_id)
                        .order_by(TurnAttachment.created_at, TurnAttachment.id)
                    )
                )
                .scalars()
                .all()
            )
            return [_info(r) for r in rows]

    async def pending_shelf(self, ctx: SessionContext, session_id: str) -> list[AttachmentInfo]:
        """What the owner shelved in this chat since its last recorded turn: the files the next
        turn tells jerv about, and the shelf shows before any turn holds them."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(TurnAttachment)
                        .where(
                            TurnAttachment.session_id == uuid.UUID(session_id),
                            TurnAttachment.shelved.is_(True),
                            TurnAttachment.turn_id.is_(None),
                        )
                        .order_by(TurnAttachment.created_at, TurnAttachment.id)
                    )
                )
                .scalars()
                .all()
            )
            return [_info(r) for r in rows]

    async def list_for_turns(
        self, ctx: SessionContext, turn_ids: Sequence[str]
    ) -> dict[str, list[AttachmentInfo]]:
        """The attachments bound to each of `turn_ids`, keyed by turn id — for
        transcript replay (one round-trip for the whole transcript). RLS-scoped, so a
        turn's out-of-scope attachment never appears; turns with none are absent from
        the map. Ordered by upload time within a turn for a stable replay."""
        if not turn_ids:
            return {}
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                (
                    await session.execute(
                        select(TurnAttachment)
                        .where(TurnAttachment.turn_id.in_([uuid.UUID(t) for t in turn_ids]))
                        .order_by(TurnAttachment.created_at, TurnAttachment.id)
                    )
                )
                .scalars()
                .all()
            )
        by_turn: dict[str, list[AttachmentInfo]] = {}
        for row in rows:
            by_turn.setdefault(str(row.turn_id), []).append(_info(row))
        return by_turn

    async def bind_to_turn(
        self,
        ctx: SessionContext,
        attachment_ids: Sequence[str],
        turn_id: str,
        *,
        session_id: str | None = None,
    ) -> None:
        """Bind pre-uploaded attachments to the user turn that referenced them, once
        that turn is recorded (pre-upload, reference-by-id). Runs under the session's
        narrowed context, so RLS physically restricts the UPDATE to in-scope rows — an
        id outside the session's firewall simply isn't matched, never bound."""
        if not attachment_ids:
            return
        stmt = (
            update(TurnAttachment)
            .where(TurnAttachment.id.in_([uuid.UUID(a) for a in attachment_ids]))
            # Never re-bind: a file already on a message stays there, so a stale id
            # sent again cannot move it off the message it belongs to.
            .where(TurnAttachment.turn_id.is_(None))
            .values(turn_id=uuid.UUID(turn_id))
        )
        if session_id is not None:
            # RLS scopes by domain, not chat: another chat's waiting file stays its own.
            stmt = stmt.where(TurnAttachment.session_id == uuid.UUID(session_id))
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(stmt)
