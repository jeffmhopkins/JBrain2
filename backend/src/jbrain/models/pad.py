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

from sqlalchemy import DateTime, Integer, Text, delete, func, select, update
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
# (`audio/<name>.wav`) and artifacts (`artifacts/<name>`) in, and the desk's own prefix: never a
# file's name.
RESERVED = frozenset({"versions", "audio", "artifacts", "desk"})
# The desk (docs/archive/BUILDER_AGENTS_PLAN.md §4.2): the files jerv and its helpers pass between
# them, kept in the root chat's pad under one prefix. The only folder a name may have.
DESK = "desk/"
# A plain file name, or a desk file's: what the `pad:<name>` reference reads unambiguously.
NAME = re.compile(r"(?:desk/)?[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# In run_python's working folder a desk file is one flat name (`desk~prices.csv`): no folder
# exists there for a snippet to swap for a link, and `~` is in no plain name, so none collides.
SANDBOX_DESK = "desk~"
# The desk's budgets, apart from the rest of the pad's, so a busy crew can't crowd jerv's own
# files out or trim their history.
DESK_MAX_FILES = 16
DESK_MAX_TOTAL_BYTES = 4_000_000
DESK_MAX_CHAT_HISTORY_BYTES = 8_000_000
# A helper stashes what it found (a table, an extract, a list of sources): a few small files.
STASH_MAX_FILES = 4
STASH_MAX_FILE_BYTES = 64_000
# Who saved a file or version that predates authorship: the pad was jerv's alone then.
JERV = "jerv"


class PadError(ValueError):
    """A refused write; the message is the sentence the model gets."""


def is_desk(name: str) -> bool:
    return name.startswith(DESK)


@dataclass(frozen=True)
class PadScope:
    """Who is reading or saving, and so what of the pad they reach. Every `PadRepo` method takes
    one: the table is owner-only and a helper runs as the owner, so Postgres cannot tell a
    helper from jerv, and this is where the desk's boundary holds."""

    # Stamped on what they save: "jerv", "owner", "helper:<child id>" or "builder:<child id>".
    writer: str
    # A helper: it sees and saves only desk files, and of another's file only the text as it
    # stands, so a detail jerv put on the desk and took out again can't be read back.
    desk_only: bool = False
    # A helper's stash limits (STASH_MAX_*).
    stash: bool = False

    def sees(self, name: str) -> bool:
        return not self.desk_only or is_desk(name)

    def sees_version_by(self, author: str) -> bool:
        return not self.desk_only or author == self.writer


JERV_SCOPE = PadScope(JERV)
OWNER_SCOPE = PadScope("owner")


def helper_scope(child_id: str) -> PadScope:
    return PadScope(f"helper:{child_id}", desk_only=True, stash=True)


def builder_scope(child_id: str) -> PadScope:
    """A builder makes its work on the desk: the desk's budgets, not a stash's."""
    return PadScope(f"builder:{child_id}", desk_only=True)


def check_name(name: object) -> str:
    base = name[len(DESK) :] if isinstance(name, str) and is_desk(name) else name
    if not isinstance(name, str) or not NAME.fullmatch(name) or base in RESERVED:
        raise PadError(
            "name must be a plain file name such as video.html or notes.md (letters, digits,"
            " dots, dashes and underscores, at most 64 characters), or a desk file's such as"
            " desk/prices.csv."
        )
    return name


def to_sandbox(name: str) -> str:
    return SANDBOX_DESK + name[len(DESK) :] if is_desk(name) else name


def from_sandbox(name: str) -> str:
    return DESK + name[len(SANDBOX_DESK) :] if name.startswith(SANDBOX_DESK) else name


def check_put(
    name: str,
    content: str,
    sizes: dict[str, int],
    *,
    scope: PadScope,
    authors: dict[str, str] | None = None,
) -> None:
    """Refuse a write past the pad's limits or outside what `scope` may save, `sizes` being the
    files it already holds and their sizes in bytes and `authors` who made each."""
    authors = authors or {}
    size = len(content.encode())
    if not scope.sees(name):
        raise PadError(
            f"A helper saves only on the desk; nothing was written. Name it desk/{name}."
        )
    owner = authors.get(name)
    if scope.desk_only and owner is not None and owner != scope.writer:
        raise PadError(
            f"{name} is {owner}'s, so only they change it; nothing was written. Ask them with"
            " tell_helper, or save your own file."
        )
    if scope.stash:
        if size > STASH_MAX_FILE_BYTES:
            raise PadError(
                f"{name} would be over {STASH_MAX_FILE_BYTES // 1000} KB, the most a helper"
                " stashes; nothing was written. Keep the table or extract to what matters."
            )
        mine = [n for n, a in authors.items() if a == scope.writer and n != name]
        if len(mine) >= STASH_MAX_FILES:
            raise PadError(
                f"You already stashed {STASH_MAX_FILES} files, the most a helper may; nothing"
                " was written. Add to one of them instead."
            )
    if size > MAX_FILE_BYTES:
        raise PadError(
            f"{name} would be over {MAX_FILE_BYTES // 1_000_000} MB; nothing was written."
            " Split it into smaller files."
        )
    desk = is_desk(name)
    held = {k: v for k, v in sizes.items() if is_desk(k) == desk}
    most, budget, what = (
        (DESK_MAX_FILES, DESK_MAX_TOTAL_BYTES, "The desk")
        if desk
        else (MAX_FILES, MAX_TOTAL_BYTES, "The pad")
    )
    if name not in held and len(held) >= most:
        raise PadError(
            f"{what} already holds {most} files, the most it may; nothing was written."
            " pad_delete one you no longer need."
        )
    if sum(v for k, v in held.items() if k != name) + size > budget:
        raise PadError(
            f"{what}'s files would be over {budget // 1_000_000} MB in all; nothing"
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
    # Who made it, and so who alone of the crew may change it (migration 0332).
    author: Mapped[str] = mapped_column(Text, server_default=JERV)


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
    # Who saved this version: a helper reads back only its own.
    author: Mapped[str] = mapped_column(Text, server_default=JERV)


@dataclass(frozen=True)
class PadEntry:
    name: str
    size: int
    lines: int
    updated_at: datetime
    version: int = 1
    note: str = ""
    author: str = JERV


def line_count(text: str) -> int:
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


class PadRepo:
    """Every method takes the reader's or writer's `PadScope`, so no caller can reach past it."""

    async def list(
        self, session: AsyncSession, chat: uuid.UUID, *, scope: PadScope
    ) -> list[PadEntry]:
        rows = await session.execute(
            select(
                PadFile.name, PadFile.content, PadFile.updated_at, PadFile.version, PadFile.author
            )
            .where(PadFile.agent_session_id == chat)
            .order_by(PadFile.name)
        )
        return [
            PadEntry(name, len(content.encode()), line_count(content), updated, version, "", author)
            for name, content, updated, version, author in rows
            if scope.sees(name)
        ]

    async def get(
        self,
        session: AsyncSession,
        chat: uuid.UUID,
        name: str,
        *,
        scope: PadScope,
        lock: bool = False,
    ) -> str | None:
        """With `lock`, the row stays locked to the transaction's end: a read that a save in
        the same transaction builds on (an edit, an append) can't be overtaken in between."""
        if not scope.sees(name):
            return None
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

    async def snapshot(
        self, session: AsyncSession, chat: uuid.UUID, *, scope: PadScope
    ) -> dict[str, tuple[str, int]]:
        """Each file's text with the version it is at, read together, so a save that lands
        between two reads can't pair one version's number with another's text."""
        rows = await session.execute(
            select(PadFile.name, PadFile.content, PadFile.version).where(
                PadFile.agent_session_id == chat
            )
        )
        return {name: (content, version) for name, content, version in rows if scope.sees(name)}

    async def get_version(
        self,
        session: AsyncSession,
        chat: uuid.UUID,
        name: str,
        version: int,
        *,
        scope: PadScope,
    ) -> str | None:
        if not scope.sees(name):
            return None
        row = (
            await session.execute(
                select(PadVersion.content, PadVersion.author).where(
                    PadVersion.agent_session_id == chat,
                    PadVersion.name == name,
                    PadVersion.version == version,
                )
            )
        ).one_or_none()
        return row[0] if row is not None and scope.sees_version_by(row[1]) else None

    async def history(
        self, session: AsyncSession, chat: uuid.UUID, name: str, *, scope: PadScope
    ) -> list[PadEntry]:
        """The file's kept versions the scope may read, the newest first."""
        if not scope.sees(name):
            return []
        rows = await session.execute(
            select(
                PadVersion.version,
                PadVersion.content,
                PadVersion.created_at,
                PadVersion.note,
                PadVersion.author,
            )
            .where(PadVersion.agent_session_id == chat, PadVersion.name == name)
            .order_by(PadVersion.version.desc())
        )
        return [
            PadEntry(name, len(content.encode()), line_count(content), created, v, note, author)
            for v, content, created, note, author in rows
            if scope.sees_version_by(author)
        ]

    async def all(
        self, session: AsyncSession, chat: uuid.UUID, *, scope: PadScope
    ) -> dict[str, str]:
        rows = await session.execute(
            select(PadFile.name, PadFile.content).where(PadFile.agent_session_id == chat)
        )
        return {name: content for name, content in rows if scope.sees(name)}

    async def put(
        self,
        session: AsyncSession,
        chat: uuid.UUID,
        name: str,
        content: str,
        note: str = "",
        *,
        scope: PadScope,
        expect: int | None = None,
    ) -> int:
        """Create or replace one file, inside the pad's limits and what `scope` may save, and
        keep the text as its next version. The version it is now at; a save that changes
        nothing makes no new one. A new file is the writer's; an edit keeps its author.

        `expect` is the version the new text was built from (0: the file did not exist):
        a save over a file that moved on since is refused, not laid over what changed."""
        check_name(name)
        # Locked, so two saves to one file (a turn's edit, the owner's restore) can't both
        # read version N and both write N+1.
        await self._lock(session, chat)
        held = (
            await session.execute(
                select(PadFile.name, func.octet_length(PadFile.content), PadFile.author).where(
                    PadFile.agent_session_id == chat
                )
            )
        ).all()
        check_put(
            name,
            content,
            {n: size for n, size, _ in held},
            scope=scope,
            authors={n: a for n, _, a in held},
        )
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
            agent_session_id=chat, name=name, content=content, version=version, author=scope.writer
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
            author=scope.writer,
        )
        await session.execute(
            ver.on_conflict_do_update(
                index_elements=[PadVersion.agent_session_id, PadVersion.name, PadVersion.version],
                set_={
                    "content": ver.excluded.content,
                    "note": ver.excluded.note,
                    "created_at": func.clock_timestamp(),
                    "author": ver.excluded.author,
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

    async def writers(
        self, session: AsyncSession, chat: uuid.UUID, name: str, *, scope: PadScope
    ) -> set[str]:
        """Everyone whose text the file holds or held: its owner and the author of each kept
        version. Not only the newest save's: jerv's edit over a helper's file, or the owner's
        restore of one, leaves mostly the helper's text, which must still read as the helper's."""
        if not scope.sees(name):
            return set()
        owner = (
            await session.execute(
                select(PadFile.author).where(PadFile.agent_session_id == chat, PadFile.name == name)
            )
        ).scalar_one_or_none()
        saved = await session.execute(
            select(PadVersion.author)
            .where(PadVersion.agent_session_id == chat, PadVersion.name == name)
            .distinct()
        )
        return {a for (a,) in saved} | ({owner} if owner is not None else set())

    async def set_author(
        self, session: AsyncSession, chat: uuid.UUID, name: str, author: str, *, scope: PadScope
    ) -> bool:
        """Hand a desk file to another member, who alone of the crew may then change it. jerv's
        to do (`desk_handoff`), never a helper's. Whether there was such a file."""
        if scope.desk_only or not is_desk(name):
            return False
        result = await session.execute(
            update(PadFile)
            .where(PadFile.agent_session_id == chat, PadFile.name == name)
            .values(author=author)
        )
        return bool(getattr(result, "rowcount", 0))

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
        await self._trim_chat_history(session, chat, desk=is_desk(name))

    async def _trim_chat_history(
        self, session: AsyncSession, chat: uuid.UUID, *, desk: bool
    ) -> None:
        """Past its budget across the chat, the oldest versions of the desk's files, or of the
        rest of the pad's, go; each file's newest (the file as it stands) always stays. Each
        part is trimmed by its own, so the desk's churn never costs jerv's history."""
        budget = DESK_MAX_CHAT_HISTORY_BYTES if desk else MAX_CHAT_HISTORY_BYTES
        on_desk = PadVersion.name.startswith(DESK, autoescape=True)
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
                .where(PadVersion.agent_session_id == chat, on_desk if desk else ~on_desk)
                .order_by(PadVersion.created_at, PadVersion.version)
            )
        ).all()
        total = sum(size for _, _, size, _ in rows)
        drop: list[tuple[str, int]] = []
        for name, version, size, current in rows:
            if total <= budget:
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

    async def delete(
        self, session: AsyncSession, chat: uuid.UUID, name: str, *, scope: PadScope
    ) -> bool:
        """A file and its versions, if the scope may delete it: a helper only its own desk
        file. Whether there was one."""
        if not scope.sees(name):
            return False
        if scope.desk_only:
            author = (
                await session.execute(
                    select(PadFile.author).where(
                        PadFile.agent_session_id == chat, PadFile.name == name
                    )
                )
            ).scalar_one_or_none()
            if author != scope.writer:
                return False
            # A file handed to a member keeps the versions others wrote, which a delete would
            # wipe with it: a crew member deletes only a file that is wholly its own.
            others = await session.execute(
                select(PadVersion.author)
                .where(
                    PadVersion.agent_session_id == chat,
                    PadVersion.name == name,
                    PadVersion.author != scope.writer,
                )
                .limit(1)
            )
            if others.first() is not None:
                return False
        await session.execute(
            delete(PadVersion).where(PadVersion.agent_session_id == chat, PadVersion.name == name)
        )
        result = await session.execute(
            delete(PadFile).where(PadFile.agent_session_id == chat, PadFile.name == name)
        )
        return bool(getattr(result, "rowcount", 0))
