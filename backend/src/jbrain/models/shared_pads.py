"""Shared pads (migration 0356): named text pads outside any one chat.

docs/archive/SHARED_PADS_PLAN.md. Jerv keeps notes here that outlast a chat (owner 2026-12-22:
"serves as memory for all the sessions"); a chat reaches only the pads the owner gives it, and
only while he has switched pads on in its settings. Every change is a numbered version that
names who made it, so any of them can be brought back.

Who may see what is decided in Postgres, not here: a context reaches a pad only when it says
who is asking (`owner_pad_context`, `jerv_pad_context`), and a Jerv chat only through its own
grant. This repo assumes nothing about the caller and reads whatever RLS lets through.
"""

from __future__ import annotations

import dataclasses
import difflib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from jbrain.db.session import SessionContext
from jbrain.models import pad_marks

MAX_PADS = 12
MAX_PAD_BYTES = 64_000
# Each pad keeps its newest 50 versions, none older than 90 days but the newest: the trim is
# the versions table's own trigger (migration 0356), past what a caller may delete.
MAX_VERSIONS = 50
KEEP_DAYS = 90
# A deleted pad waits this long for the owner to bring it back.
DELETED_DAYS = 30
MAX_TOP_LINES = 40
# Mirrors the table's CHECK: a title the owner reads, that a tool argument can carry whole.
NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._'&()-]{0,46}[A-Za-z0-9.)])?")
OWNER = "owner"

Mode = Literal["read", "edit"]
Kind = Literal[
    "create",
    "edit",
    "rename",
    "merge",
    "tidy",
    "delete",
    "undelete",
    "restore",
    "undo",
    "top",
    "clear_mark",
]
Marks = list[dict[str, Any]]


class SharedPadError(ValueError):
    """A refused change; the message is the sentence the owner or the model gets."""


class SharedPadNotFound(SharedPadError):
    """No such pad or version, as this reader may see them."""


def owner_pad_context(ctx: SessionContext) -> SessionContext:
    """The owner's own pad routes: every pad, the deleted ones too."""
    return dataclasses.replace(ctx, agent_role=OWNER, agent_session_id="")


def jerv_pad_context(ctx: SessionContext, chat: uuid.UUID | str) -> SessionContext:
    """A Jerv turn in `chat`: only the pads that chat holds a grant on, while it may."""
    # Canonical form: the database compares it as text with the chat's own id.
    return dataclasses.replace(ctx, agent_role="jerv", agent_session_id=str(uuid.UUID(str(chat))))


def check_name(name: str) -> str:
    name = " ".join(name.split())
    if not NAME.fullmatch(name):
        raise SharedPadError(
            "A pad's name is 1 to 48 letters, digits, spaces and . _ ' & ( ) -,"
            " starting with a letter or digit."
        )
    return name


def task_pad_name(title: str) -> str:
    """A task's title as a pad name: the characters a name allows, else "Task pad". A task
    pad's name is never matched against the chats' pads, so two tasks may share one."""
    kept = " ".join(re.sub(r"[^A-Za-z0-9 ._'&()-]", " ", title).split())[:48].strip(" ._'&(-")
    return kept if kept and NAME.fullmatch(kept) else "Task pad"


def check_body(body: str, *, before: str = "") -> None:
    if (n := pad_marks.fence_line(body, before)) is not None:
        # Only the box draws a fence, around a source block, when a pad is read.
        raise SharedPadError(f"Line {n} starts with ':::', which only the box writes.")
    size = len(body.encode())
    if size > MAX_PAD_BYTES:
        raise SharedPadError(
            f"That is {size // 1000} KB; a shared pad holds at most {MAX_PAD_BYTES // 1000} KB."
        )


def line_count(body: str) -> int:
    return body.count("\n") + (1 if body and not body.endswith("\n") else 0)


def unpatch(after: str, before: str, now: str, version: int) -> str:
    """`now` with the change from `before` to `after` taken back, each changed run (with a line
    on either side, so a bare insertion has somewhere to stand) found as whole lines exactly
    once in `now`."""
    old, new = before.split("\n"), after.split("\n")
    out = now.split("\n")
    hunks = [
        op
        for op in difflib.SequenceMatcher(a=new, b=old, autojunk=False).get_opcodes()
        if op[0] != "equal"
    ]
    # From the bottom up, so a run put back never shifts one still to find.
    for _, i1, i2, j1, j2 in reversed(hunks):
        lo, hi = max(0, i1 - 1), min(len(new), i2 + 1)
        find = new[lo:hi]
        put = new[lo:i1] + old[j1:j2] + new[i2:hi]
        at = [k for k in range(len(out) - len(find) + 1) if out[k : k + len(find)] == find]
        if not find or len(at) != 1:
            raise SharedPadError(
                f"A later change touched the lines version {version} changed, so it can't be"
                " undone on its own; History shows each version to restore."
            )
        out[at[0] : at[0] + len(find)] = put
    return "\n".join(out)


@dataclass(frozen=True)
class SharedPad:
    id: uuid.UUID
    name: str
    version: int
    size: int
    lines: int
    top_lines: int
    updated_at: datetime
    deleted_at: datetime | None
    task_id: uuid.UUID | None
    # Who made the newest version: "owner" or a chat's id.
    last_writer: str
    last_kind: str
    # How many chats hold a grant on it (as the reader may see them).
    chats: int


@dataclass(frozen=True)
class PadVersion:
    version: int
    writer: str
    kind: str
    note: str
    size: int
    created_at: datetime
    marked: bool = False


@dataclass(frozen=True)
class PadText:
    """A version's text and its source blocks."""

    version: int
    body: str
    marks: Marks


@dataclass(frozen=True)
class PadChat:
    id: uuid.UUID
    title: str
    mode: Mode
    on: bool


_PAD_COLUMNS = """
    p.id, p.name, p.version, octet_length(p.body) AS size, p.body, p.top_lines, p.updated_at,
    p.deleted_at, p.task_id,
    (SELECT v.writer FROM app.shared_pad_versions v
      WHERE v.pad_id = p.id ORDER BY v.version DESC LIMIT 1) AS last_writer,
    (SELECT v.kind FROM app.shared_pad_versions v
      WHERE v.pad_id = p.id ORDER BY v.version DESC LIMIT 1) AS last_kind,
    (SELECT count(*) FROM app.shared_pad_grants g WHERE g.pad_id = p.id
      AND (g.expires_at IS NULL OR g.expires_at > now())) AS chats
"""


def _pad(row: Any) -> SharedPad:
    return SharedPad(
        id=row.id,
        name=row.name,
        version=row.version,
        size=row.size,
        lines=line_count(row.body),
        top_lines=row.top_lines,
        updated_at=row.updated_at,
        deleted_at=row.deleted_at,
        task_id=row.task_id,
        last_writer=row.last_writer or OWNER,
        last_kind=row.last_kind or "create",
        chats=row.chats,
    )


def _refusal(exc: DBAPIError) -> SharedPadError | None:
    """The database's own refusals, in words; anything else is a real error."""
    msg = str(exc.orig) if exc.orig is not None else str(exc)
    if "shared_pads_live_name_idx" in msg:
        return SharedPadError("A pad with that name already exists.")
    if "already 12 shared pads" in msg:
        return SharedPadError(f"There are already {MAX_PADS} shared pads; delete one first.")
    for words in (
        "only the owner turns shared pads on",
        "this chat may not use shared pads",
        "this chat may not make shared pads",
        "a change from a chat that read outside text is marked",
        "only the owner clears a mark",
        "a chat that read outside text does not rename a pad",
        "a task's own pad is not given to a chat",
        "a task's own pad is renamed or deleted only by the owner",
        "a task's run makes no shared pads",
        "turn shared pads off in this chat before sharing it",
    ):
        if words in msg:
            return SharedPadError(words[0].upper() + words[1:] + ".")
    return None


class SharedPadRepo:
    """Reads and writes under whatever context the session carries; RLS is the firewall."""

    async def list(
        self, db: AsyncSession, *, deleted: bool = False, tasks: bool = False
    ) -> list[SharedPad]:
        rows = await db.execute(
            text(
                f"SELECT {_PAD_COLUMNS} FROM app.shared_pads p"
                " WHERE (p.deleted_at IS NOT NULL) = :deleted"
                " AND (p.task_id IS NOT NULL) = :tasks"
                " ORDER BY p.updated_at DESC"
            ),
            {"deleted": deleted, "tasks": tasks},
        )
        return [_pad(r) for r in rows]

    async def task_pad(self, db: AsyncSession, task_id: uuid.UUID) -> SharedPad | None:
        """A scheduled task's own pad, or None before its switch was first turned on."""
        row = (
            await db.execute(
                text(f"SELECT {_PAD_COLUMNS} FROM app.shared_pads p WHERE p.task_id = :task"),
                {"task": task_id},
            )
        ).first()
        return _pad(row) if row else None

    async def ensure_task_pad(self, db: AsyncSession, task_id: uuid.UUID, title: str) -> SharedPad:
        """The task's own pad, made (owner only) the first time its switch goes on. One the owner
        deleted comes back: `task_id` is unique, so it is the only pad the task can have."""
        held = await self.task_pad(db, task_id)
        if held is not None and held.deleted_at is not None:
            await self.change(db, held.id, writer=OWNER, deleted=False)
            held = await self.task_pad(db, task_id)
        if held is not None:
            return held
        await self.create(db, task_pad_name(title), "", writer=OWNER, task_id=task_id)
        made = await self.task_pad(db, task_id)
        assert made is not None
        return made

    async def drop_lapsing(self, db: AsyncSession, chat: uuid.UUID) -> None:
        """A run's grants, once it ends: they lapse anyway, and would only pile up."""
        await db.execute(
            text(
                "DELETE FROM app.shared_pad_grants"
                " WHERE agent_session_id = :chat AND expires_at IS NOT NULL"
            ),
            {"chat": chat},
        )

    async def get(self, db: AsyncSession, pad_id: uuid.UUID) -> SharedPad | None:
        row = (
            await db.execute(
                text(f"SELECT {_PAD_COLUMNS} FROM app.shared_pads p WHERE p.id = :id"),
                {"id": pad_id},
            )
        ).first()
        return _pad(row) if row else None

    async def by_name(self, db: AsyncSession, name: str) -> SharedPad | None:
        row = (
            await db.execute(
                text(
                    f"SELECT {_PAD_COLUMNS} FROM app.shared_pads p"
                    " WHERE lower(p.name) = lower(:name) AND p.deleted_at IS NULL"
                    " AND p.task_id IS NULL"
                ),
                {"name": " ".join(name.split())},
            )
        ).first()
        return _pad(row) if row else None

    async def body(
        self, db: AsyncSession, pad_id: uuid.UUID, version: int | None = None
    ) -> str | None:
        if version is None:
            sql = "SELECT body FROM app.shared_pads WHERE id = :id"
        else:
            sql = "SELECT body FROM app.shared_pad_versions WHERE pad_id = :id AND version = :v"
        return (await db.execute(text(sql), {"id": pad_id, "v": version})).scalar()

    async def text(
        self, db: AsyncSession, pad_id: uuid.UUID, version: int | None = None
    ) -> PadText | None:
        """A version's text and marks; the pad as it stands when `version` is None."""
        row = (
            await db.execute(
                text(
                    "SELECT v.version, v.body, v.marks FROM app.shared_pad_versions v"
                    " WHERE v.pad_id = :id AND v.version = coalesce(:v,"
                    " (SELECT p.version FROM app.shared_pads p WHERE p.id = :id))"
                ),
                {"id": pad_id, "v": version},
            )
        ).first()
        return PadText(row.version, row.body, list(row.marks or [])) if row else None

    async def create(
        self,
        db: AsyncSession,
        name: str,
        body: str,
        *,
        writer: str,
        task_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """A new pad. The owner's routes insert it; a Jerv chat (`writer` its id) goes through
        `app.shared_pad_create`, which also gives that chat Edit on it and nothing else."""
        name = check_name(name)
        body = pad_marks.one_line_breaks(body)
        check_body(body)
        try:
            async with db.begin_nested():
                if writer != OWNER:
                    return (
                        await db.execute(
                            text("SELECT app.shared_pad_create(:name, :body)"),
                            {"name": name, "body": body},
                        )
                    ).scalar_one()
                pad_id = (
                    await db.execute(
                        text(
                            "INSERT INTO app.shared_pads (name, body, task_id)"
                            " VALUES (:name, :body, :task) RETURNING id"
                        ),
                        {"name": name, "body": body, "task": task_id},
                    )
                ).scalar_one()
                await self._version(db, pad_id, 1, body, writer, "create")
                return pad_id
        except DBAPIError as exc:
            refused = _refusal(exc)
            if refused is None:
                raise
            raise refused from exc

    async def write(
        self,
        db: AsyncSession,
        pad_id: uuid.UUID,
        body: str | None,
        *,
        writer: str,
        kind: Kind = "edit",
        note: str = "",
        expect: int | None = None,
        name: str | None = None,
        top_lines: int | None = None,
        deleted: bool | None = None,
        outside: bool = False,
        sources: list[tuple[str, Marks]] | None = None,
        marks: Marks | None = None,
        kept: str = "",
    ) -> int:
        """One change as one new version, under the pad's row lock. `expect` is the version the
        writer last read: a pad another writer changed since is refused, not overwritten. A
        `body` of None keeps the text as it stands under that lock, so a rename can't write back
        an edit's older text.

        The version's marks follow its lines from the text it replaces (and from `sources`, the
        other pads a merge folds in); `outside` says the writer's chat has read outside text, so
        each line it adds is marked. `marks` sets them outright, for a restore or a Clear mark.
        `kept` is earlier text a restore brings back, whose old fence lines it may bring too."""
        now = (
            await db.execute(
                text(
                    "SELECT version, name, body, top_lines, deleted_at FROM app.shared_pads"
                    " WHERE id = :id FOR UPDATE"
                ),
                {"id": pad_id},
            )
        ).first()
        if now is None:
            raise SharedPadNotFound("No such pad.")
        # Stored text never holds a break but a newline, whoever writes it (pad_marks).
        text_now: str = now.body if body is None else pad_marks.one_line_breaks(body)
        # A fence line already in a kept version is the owner's from before S2 (no writer can
        # add one since), so text brought back from a kept version may carry it again.
        old_text = [now.body, kept, *(t for t, _ in sources or [])]
        check_body(text_now, before="\n".join(old_text))
        if expect is not None and now.version != expect:
            raise SharedPadError(
                f"The pad changed since version {expect}; it is at version {now.version}."
                " Read it again."
            )
        version = now.version + 1
        current = await self.text(db, pad_id, now.version)
        held: Marks = current.marks if current is not None else []
        if marks is not None:
            new_marks = marks
        elif body is None:
            new_marks = held
        else:
            new_marks = pad_marks.carry(
                [(now.body, held), *(sources or [])], text_now, outside=outside
            )
        sets = {
            "body": text_now,
            "version": version,
            "name": check_name(name) if name is not None else now.name,
            "top": now.top_lines if top_lines is None else top_lines,
        }
        if not 0 <= sets["top"] <= MAX_TOP_LINES:
            raise SharedPadError(f"A pad's top is 0 to {MAX_TOP_LINES} lines.")
        gone = now.deleted_at is not None if deleted is None else deleted
        try:
            async with db.begin_nested():
                await db.execute(
                    text(
                        "UPDATE app.shared_pads SET body = :body, version = :version,"
                        " name = :name, top_lines = :top, updated_at = now(),"
                        " deleted_at = CASE WHEN :gone THEN coalesce(deleted_at, now()) END"
                        " WHERE id = :id"
                    ),
                    {**sets, "gone": gone, "id": pad_id},
                )
                await self._version(db, pad_id, version, text_now, writer, kind, note, new_marks)
        except DBAPIError as exc:
            refused = _refusal(exc)
            if refused is None:
                raise
            raise refused from exc
        return version

    async def _version(
        self,
        db: AsyncSession,
        pad_id: uuid.UUID,
        version: int,
        body: str,
        writer: str,
        kind: str,
        note: str = "",
        marks: Marks | None = None,
    ) -> None:
        await db.execute(
            text(
                "INSERT INTO app.shared_pad_versions"
                " (pad_id, version, body, writer, kind, note, marks)"
                " VALUES (:id, :v, :body, :writer, :kind, :note, CAST(:marks AS jsonb))"
            ),
            {
                "id": pad_id,
                "v": version,
                "body": body,
                "writer": writer,
                "kind": kind,
                "note": note[:200],
                "marks": json.dumps(marks or []),
            },
        )

    async def change(
        self,
        db: AsyncSession,
        pad_id: uuid.UUID,
        *,
        writer: str,
        name: str | None = None,
        top_lines: int | None = None,
        deleted: bool | None = None,
        expect: int | None = None,
    ) -> int | None:
        """A rename, a new top, a delete or an undelete, as one version with the text unchanged.
        A change that changes nothing (a second delete, say) writes none and returns None.
        `expect` refuses it over a pad changed since that version, as `write` does."""
        pad = await self.get(db, pad_id)
        if pad is None:
            raise SharedPadNotFound("No such pad.")
        if name is not None and check_name(name) == pad.name:
            name = None
        if top_lines == pad.top_lines:
            top_lines = None
        if deleted is not None and deleted == (pad.deleted_at is not None):
            deleted = None
        if name is None and top_lines is None and deleted is None:
            return None
        kind: Kind = (
            "rename"
            if name is not None
            else "top"
            if top_lines is not None
            else "delete"
            if deleted
            else "undelete"
        )
        return await self.write(
            db,
            pad_id,
            None,
            writer=writer,
            kind=kind,
            name=name,
            top_lines=top_lines,
            deleted=deleted,
            expect=expect,
        )

    async def lock(self, db: AsyncSession, pad_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Each pad's version, its row held until the transaction ends, in a fixed order so two
        merges can't deadlock."""
        rows = await db.execute(
            text(
                "SELECT id, version FROM app.shared_pads WHERE id = ANY(:ids)"
                " ORDER BY id FOR UPDATE"
            ),
            {"ids": sorted(pad_ids)},
        )
        return {r.id: r.version for r in rows}

    async def restore(
        self, db: AsyncSession, pad_id: uuid.UUID, version: int, *, writer: str
    ) -> int:
        """An earlier version's text as the newest version: the one it replaces is kept too.
        It brings back that version's marks, so restoring past a Clear mark brings it back."""
        old = await self.text(db, pad_id, version)
        if old is None:
            raise SharedPadNotFound("No such version.")
        return await self.write(
            db,
            pad_id,
            old.body,
            writer=writer,
            kind="restore",
            note=f"restored v{version}",
            marks=old.marks,
            kept=old.body,
        )

    async def undo(
        self,
        db: AsyncSession,
        pad_id: uuid.UUID,
        version: int,
        *,
        writer: str,
        outside: bool = False,
    ) -> int:
        """Take back version `version`'s own change, as a new version, keeping every later one:
        each of its changed runs is put back where it still stands as that version left it. A
        later change to the same lines refuses it, since History is the way to pick then."""
        before = await self.text(db, pad_id, version - 1) if version > 1 else None
        after = await self.text(db, pad_id, version)
        if before is None or after is None:
            raise SharedPadNotFound(f"Version {version} or the one before it is no longer kept.")
        now = await self.text(db, pad_id)
        assert now is not None
        if before.body == after.body:
            raise SharedPadError(f"Version {version} did not change the text; nothing to undo.")
        undone = (
            before.body
            if now.version == version
            else unpatch(after.body, before.body, now.body, version)
        )
        return await self.write(
            db,
            pad_id,
            undone,
            writer=writer,
            kind="undo",
            note=f"undid v{version}",
            outside=outside,
            sources=[(before.body, before.marks)],
            expect=now.version,
        )

    async def clear_mark(
        self, db: AsyncSession, pad_id: uuid.UUID, line: int, *, expect: int | None = None
    ) -> int:
        """The owner's Clear mark: the span holding `line` loses its mark, as a new version."""
        now = await self.text(db, pad_id)
        if now is None:
            raise SharedPadNotFound("No such pad.")
        kept = [m for m in now.marks if not int(m["from"]) <= line <= int(m["to"])]
        if len(kept) == len(now.marks):
            raise SharedPadError(f"Line {line} is not in a marked block.")
        return await self.write(
            db,
            pad_id,
            None,
            writer=OWNER,
            kind="clear_mark",
            note=f"cleared the mark at line {line}",
            expect=expect,
            marks=kept,
        )

    async def history(self, db: AsyncSession, pad_id: uuid.UUID) -> list[PadVersion]:
        rows = await db.execute(
            text(
                "SELECT version, writer, kind, note, octet_length(body) AS size, created_at,"
                " jsonb_array_length(marks) > 0 AS marked"
                " FROM app.shared_pad_versions WHERE pad_id = :id ORDER BY version DESC"
            ),
            {"id": pad_id},
        )
        return [
            PadVersion(r.version, r.writer, r.kind, r.note, r.size, r.created_at, r.marked)
            for r in rows
        ]

    async def purge_deleted(self, db: AsyncSession) -> int:
        """Pads deleted more than DELETED_DAYS ago, gone for good."""
        result = await db.execute(
            text(
                "DELETE FROM app.shared_pads"
                f" WHERE deleted_at < now() - interval '{DELETED_DAYS} days'"
            )
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def switch(self, db: AsyncSession, chat: uuid.UUID) -> bool | None:
        return (
            await db.execute(
                text("SELECT shared_pads_on FROM app.agent_sessions WHERE id = :id"), {"id": chat}
            )
        ).scalar()

    async def set_switch(self, db: AsyncSession, chat: uuid.UUID, on: bool) -> None:
        try:
            async with db.begin_nested():
                await db.execute(
                    text("SELECT 1 FROM app.agent_sessions WHERE id = :id FOR UPDATE"),
                    {"id": chat},
                )
                await db.execute(
                    text("UPDATE app.agent_sessions SET shared_pads_on = :on WHERE id = :id"),
                    {"on": on, "id": chat},
                )
        except DBAPIError as exc:
            refused = _refusal(exc)
            if refused is None:
                raise
            raise refused from exc

    async def grants(self, db: AsyncSession, chat: uuid.UUID) -> dict[uuid.UUID, Mode]:
        rows = await db.execute(
            text(
                "SELECT pad_id, mode FROM app.shared_pad_grants g WHERE agent_session_id = :chat"
                " AND (g.expires_at IS NULL OR g.expires_at > now())"
            ),
            {"chat": chat},
        )
        return {r.pad_id: r.mode for r in rows}

    async def set_grant(
        self,
        db: AsyncSession,
        chat: uuid.UUID,
        pad_id: uuid.UUID,
        mode: Mode | None,
        *,
        seconds: int | None = None,
    ) -> None:
        """One chat's mode on one pad. `seconds` makes it lapse, as a task run's grants do; the
        owner's own pick never does, and replaces a lapsing one."""
        if mode is None:
            await db.execute(
                text(
                    "DELETE FROM app.shared_pad_grants"
                    " WHERE agent_session_id = :chat AND pad_id = :pad"
                ),
                {"chat": chat, "pad": pad_id},
            )
            return
        try:
            async with db.begin_nested():
                await db.execute(
                    text(
                        "INSERT INTO app.shared_pad_grants"
                        " (agent_session_id, pad_id, mode, expires_at)"
                        " VALUES (:chat, :pad, :mode,"
                        " now() + make_interval(secs => CAST(:secs AS double precision)))"
                        " ON CONFLICT (agent_session_id, pad_id) DO UPDATE"
                        " SET mode = :mode, expires_at = EXCLUDED.expires_at"
                    ),
                    {"chat": chat, "pad": pad_id, "mode": mode, "secs": seconds},
                )
        except IntegrityError as exc:
            raise SharedPadError("No such chat or pad.") from exc
        except DBAPIError as exc:
            refused = _refusal(exc)
            if refused is None:
                raise
            raise refused from exc

    async def chats(self, db: AsyncSession, pad_id: uuid.UUID) -> list[PadChat]:
        rows = await db.execute(
            text(
                "SELECT s.id, s.title, g.mode, s.shared_pads_on FROM app.shared_pad_grants g"
                " JOIN app.agent_sessions s ON s.id = g.agent_session_id"
                " WHERE g.pad_id = :pad AND (g.expires_at IS NULL OR g.expires_at > now())"
                " ORDER BY s.last_active_at DESC"
            ),
            {"pad": pad_id},
        )
        return [PadChat(r.id, r.title or "", r.mode, r.shared_pads_on) for r in rows]

    async def writer_titles(self, db: AsyncSession, writers: list[str]) -> dict[str, str]:
        """The chat titles behind version writers, so History names a chat and not its id. A
        writer that is no chat (the owner, or a chat deleted since) is left out."""
        ids: list[uuid.UUID] = []
        for w in set(writers):
            try:
                ids.append(uuid.UUID(w))
            except ValueError:
                continue
        if not ids:
            return {}
        rows = await db.execute(
            text("SELECT id, title FROM app.agent_sessions WHERE id = ANY(:ids)"), {"ids": ids}
        )
        return {str(r.id): r.title or "Untitled chat" for r in rows}
