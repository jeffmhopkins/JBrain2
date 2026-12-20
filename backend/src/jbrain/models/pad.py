"""A chat's pad (migration 0323): named text files the agent writes and edits in place.

A long piece of work (a video page, a document, a script) used to live only in the model's
own output: every revision meant writing the whole thing again from memory, minutes of tokens
that a cut-off call threw away (owner 2026-12-17). The pad keeps it in the database instead,
so a fix is a find-and-replace, a read is a range of lines, and a failed plan step leaves the
work where it was. Owner-only with FORCE RLS like the chat's video drafts; files go with their
chat.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import DateTime, Integer, Text, delete, func, select
from sqlalchemy.dialects.postgresql import UUID, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.core import Base

MAX_FILES = 24
MAX_FILE_BYTES = 1_000_000
# Each save keeps the text it wrote as a numbered version, so an edit that went wrong is
# undone by restoring one (owner 2026-12-17: "revisions control too"); the oldest past this go.
MAX_VERSIONS = 20
# What one chat's pad may hold: 24 files of 1 MB, each with 20 versions, would be half a
# gigabyte a chat. The files as they stand are capped (a write past it is refused), and the
# kept versions are trimmed oldest first, per file and across the chat, never refused.
MAX_TOTAL_BYTES = 8_000_000
MAX_HISTORY_BYTES = 6_000_000
MAX_CHAT_HISTORY_BYTES = 24_000_000
# The folders run_python puts earlier versions (`versions/<name>@<n>`), tracks
# (`audio/<name>.wav`) and artifacts (`artifacts/<name>`) in: never a file's name.
RESERVED = frozenset({"versions", "audio", "artifacts"})
# A plain file name: what run_python sees as a file in its working folder, so no folders,
# and the `pad:<name>` reference reads it unambiguously.
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class PadError(ValueError):
    """A refused write; the message is the sentence the model gets."""


def check_name(name: object) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name) or name in RESERVED:
        raise PadError(
            "name must be a plain file name such as video.html or notes.md: letters, digits,"
            " dots, dashes and underscores, at most 64 characters, no folders."
        )
    return name


def check_put(name: str, content: str, sizes: dict[str, int]) -> None:
    """Refuse a write past the pad's limits, `sizes` being the files it already holds and
    their sizes in bytes."""
    size = len(content.encode())
    if size > MAX_FILE_BYTES:
        raise PadError(
            f"{name} would be over {MAX_FILE_BYTES // 1_000_000} MB; nothing was written."
            " Split it into smaller files."
        )
    if name not in sizes and len(sizes) >= MAX_FILES:
        raise PadError(
            f"The pad already holds {MAX_FILES} files, the most it may; nothing was written."
            " pad_delete one you no longer need."
        )
    if sum(v for k, v in sizes.items() if k != name) + size > MAX_TOTAL_BYTES:
        raise PadError(
            f"The pad's files would be over {MAX_TOTAL_BYTES // 1_000_000} MB in all; nothing"
            " was written. pad_delete what you no longer need."
        )


class PadFile(Base):
    __tablename__ = "chat_pad_files"
    __table_args__ = {"schema": "app"}

    agent_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PadVersion(Base):
    __tablename__ = "chat_pad_versions"
    __table_args__ = {"schema": "app"}

    agent_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    # What saved it ("pad_edit, 2 changes", "run_python", "restored v3"), for the history.
    note: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


@dataclass(frozen=True)
class PadEntry:
    name: str
    size: int
    lines: int
    updated_at: datetime
    version: int = 1
    note: str = ""


def line_count(text: str) -> int:
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


class PadRepo:
    async def list(self, session: AsyncSession, chat: uuid.UUID) -> list[PadEntry]:
        rows = await session.execute(
            select(PadFile.name, PadFile.content, PadFile.updated_at, PadFile.version)
            .where(PadFile.agent_session_id == chat)
            .order_by(PadFile.name)
        )
        return [
            PadEntry(name, len(content.encode()), line_count(content), updated, version)
            for name, content, updated, version in rows
        ]

    async def get(
        self, session: AsyncSession, chat: uuid.UUID, name: str, *, lock: bool = False
    ) -> str | None:
        """With `lock`, the row stays locked to the transaction's end: a read that a save in
        the same transaction builds on (an edit, an append) can't be overtaken in between."""
        if lock:
            await self._lock(session, chat)
        return (
            await session.execute(
                select(PadFile.content).where(
                    PadFile.agent_session_id == chat, PadFile.name == name
                )
            )
        ).scalar_one_or_none()

    async def _lock(self, session: AsyncSession, chat: uuid.UUID) -> None:
        """Every row of the chat's pad, in name order: every writer takes the same locks in
        the same order, so two of them wait on each other rather than deadlock."""
        await session.execute(
            select(PadFile.name)
            .where(PadFile.agent_session_id == chat)
            .order_by(PadFile.name)
            .with_for_update()
        )

    async def snapshot(self, session: AsyncSession, chat: uuid.UUID) -> dict[str, tuple[str, int]]:
        """Each file's text with the version it is at, read together, so a save that lands
        between two reads can't pair one version's number with another's text."""
        rows = await session.execute(
            select(PadFile.name, PadFile.content, PadFile.version).where(
                PadFile.agent_session_id == chat
            )
        )
        return {name: (content, version) for name, content, version in rows}

    async def get_version(
        self, session: AsyncSession, chat: uuid.UUID, name: str, version: int
    ) -> str | None:
        return (
            await session.execute(
                select(PadVersion.content).where(
                    PadVersion.agent_session_id == chat,
                    PadVersion.name == name,
                    PadVersion.version == version,
                )
            )
        ).scalar_one_or_none()

    async def history(self, session: AsyncSession, chat: uuid.UUID, name: str) -> list[PadEntry]:
        """The file's kept versions, the newest first."""
        rows = await session.execute(
            select(PadVersion.version, PadVersion.content, PadVersion.created_at, PadVersion.note)
            .where(PadVersion.agent_session_id == chat, PadVersion.name == name)
            .order_by(PadVersion.version.desc())
        )
        return [
            PadEntry(name, len(content.encode()), line_count(content), created, version, note)
            for version, content, created, note in rows
        ]

    async def all(self, session: AsyncSession, chat: uuid.UUID) -> dict[str, str]:
        rows = await session.execute(
            select(PadFile.name, PadFile.content).where(PadFile.agent_session_id == chat)
        )
        return {name: content for name, content in rows}

    async def put(
        self,
        session: AsyncSession,
        chat: uuid.UUID,
        name: str,
        content: str,
        note: str = "",
        *,
        expect: int | None = None,
    ) -> int:
        """Create or replace one file, inside the pad's limits, and keep the text as its next
        version. The version it is now at; a save that changes nothing makes no new one.

        `expect` is the version the new text was built from (0: the file did not exist):
        a save over a file that moved on since is refused, not laid over what changed."""
        check_name(name)
        # Locked, so two saves to one file (a turn's edit, the owner's restore) can't both
        # read version N and both write N+1.
        await self._lock(session, chat)
        sizes = {
            n: size
            for n, size in await session.execute(
                select(PadFile.name, func.octet_length(PadFile.content)).where(
                    PadFile.agent_session_id == chat
                )
            )
        }
        check_put(name, content, sizes)
        old = (
            await session.execute(
                select(PadFile.content, PadFile.version).where(
                    PadFile.agent_session_id == chat, PadFile.name == name
                )
            )
        ).one_or_none()
        if expect is not None and (old[1] if old is not None else 0) != expect:
            now = f"is at version {old[1]}" if old is not None else "was deleted"
            raise PadError(
                f"{name} {now} since this run read it, so its result was not saved over that."
            )
        if old is not None and old[0] == content:
            return old[1]
        version = old[1] + 1 if old is not None else 1
        stmt = insert(PadFile).values(
            agent_session_id=chat, name=name, content=content, version=version
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[PadFile.agent_session_id, PadFile.name],
                set_={
                    "content": stmt.excluded.content,
                    "version": stmt.excluded.version,
                    "updated_at": func.now(),
                },
            )
        )
        # A file made again after its versions were pruned can meet an old number: the newer
        # text wins it.
        ver = insert(PadVersion).values(
            agent_session_id=chat,
            name=name,
            version=version,
            content=content,
            note=note[:200],
            # The moment of this statement, not of the transaction: a run_python save writes
            # several files in one, and the chat-wide trim goes oldest first by this.
            created_at=func.clock_timestamp(),
        )
        await session.execute(
            ver.on_conflict_do_update(
                index_elements=[PadVersion.agent_session_id, PadVersion.name, PadVersion.version],
                set_={
                    "content": ver.excluded.content,
                    "note": ver.excluded.note,
                    "created_at": func.clock_timestamp(),
                },
            )
        )
        await session.execute(
            delete(PadVersion).where(
                PadVersion.agent_session_id == chat,
                PadVersion.name == name,
                PadVersion.version <= version - MAX_VERSIONS,
            )
        )
        await self._trim_history(session, chat, name, version)
        return version

    async def _trim_history(
        self, session: AsyncSession, chat: uuid.UUID, name: str, newest: int
    ) -> None:
        """Past MAX_HISTORY_BYTES, the oldest versions go; the newest always stays."""
        rows = await session.execute(
            select(PadVersion.version, func.octet_length(PadVersion.content))
            .where(PadVersion.agent_session_id == chat, PadVersion.name == name)
            .order_by(PadVersion.version.desc())
        )
        total, cut = 0, None
        for version, size in rows:
            total += size
            if total > MAX_HISTORY_BYTES and version != newest:
                cut = version
                break
        if cut is not None:
            await session.execute(
                delete(PadVersion).where(
                    PadVersion.agent_session_id == chat,
                    PadVersion.name == name,
                    PadVersion.version <= cut,
                )
            )
        await self._trim_chat_history(session, chat)

    async def _trim_chat_history(self, session: AsyncSession, chat: uuid.UUID) -> None:
        """Past MAX_CHAT_HISTORY_BYTES across the chat, its oldest versions go; each file's
        newest (the file as it stands) always stays."""
        rows = (
            await session.execute(
                select(
                    PadVersion.name,
                    PadVersion.version,
                    func.octet_length(PadVersion.content),
                    PadFile.version,
                )
                .join(
                    PadFile,
                    (PadFile.agent_session_id == PadVersion.agent_session_id)
                    & (PadFile.name == PadVersion.name),
                )
                .where(PadVersion.agent_session_id == chat)
                .order_by(PadVersion.created_at, PadVersion.version)
            )
        ).all()
        total = sum(size for _, _, size, _ in rows)
        drop: list[tuple[str, int]] = []
        for name, version, size, current in rows:
            if total <= MAX_CHAT_HISTORY_BYTES:
                break
            if version != current:
                drop.append((name, version))
                total -= size
        for name, version in drop:
            await session.execute(
                delete(PadVersion).where(
                    PadVersion.agent_session_id == chat,
                    PadVersion.name == name,
                    PadVersion.version == version,
                )
            )

    async def delete(self, session: AsyncSession, chat: uuid.UUID, name: str) -> bool:
        """A file and its versions. Whether there was one."""
        await session.execute(
            delete(PadVersion).where(PadVersion.agent_session_id == chat, PadVersion.name == name)
        )
        result = await session.execute(
            delete(PadFile).where(PadFile.agent_session_id == chat, PadFile.name == name)
        )
        return bool(getattr(result, "rowcount", 0))
