"""The owner's shared pads routes: the All pads page, one pad's text and history, and a chat's
Shared pads switch and per-pad modes (docs/archive/SHARED_PADS_PLAN.md S1, the binding mock
`docs/mocks/shared-pads/`).

Owner-only. Every route runs under `owner_pad_context`, the one context that reaches every pad
(migration 0356); the routes decide nothing about who may see what.
"""

from __future__ import annotations

import asyncio
import difflib
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent.sharedpadtools import MAX_TOP_CHARS
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.db.session import scoped_session
from jbrain.models import pad_marks
from jbrain.models.shared_pads import (
    MAX_PAD_BYTES,
    MAX_TOP_LINES,
    OWNER,
    PadVersion,
    SharedPad,
    SharedPadError,
    SharedPadNotFound,
    SharedPadRepo,
    owner_pad_context,
)

router = APIRouter(dependencies=[Depends(owner_only)])

MAX_DIFF_CHARS = 16_000


class PadOut(BaseModel):
    id: str
    name: str
    version: int
    size: int
    lines: int
    top_lines: int
    updated_at: datetime
    deleted_at: datetime | None
    task_id: str | None
    last_writer: str
    last_kind: str
    chats: int
    # The chat that made the last change, by title; empty for the owner or a deleted chat.
    last_writer_title: str = ""

    @classmethod
    def of(cls, p: SharedPad, titles: dict[str, str] | None = None) -> PadOut:
        return cls(
            last_writer_title=(titles or {}).get(p.last_writer, ""),
            id=str(p.id),
            name=p.name,
            version=p.version,
            size=p.size,
            lines=p.lines,
            top_lines=p.top_lines,
            updated_at=p.updated_at,
            deleted_at=p.deleted_at,
            task_id=str(p.task_id) if p.task_id else None,
            last_writer=p.last_writer,
            last_kind=p.last_kind,
            chats=p.chats,
        )


class MarkOut(BaseModel):
    """A source block: lines `from` to `to` came from a chat that had read outside text."""

    from_line: int = Field(serialization_alias="from")
    to: int
    at: str


class PadTextOut(BaseModel):
    id: str
    version: int
    content: str
    diff_from: int | None = None
    # The version's source blocks; none on a diff.
    marks: list[MarkOut] = Field(default_factory=list)


class VersionOut(BaseModel):
    version: int
    writer: str
    kind: str
    note: str
    size: int
    created_at: datetime
    marked: bool = False
    writer_title: str = ""

    @classmethod
    def of(cls, v: PadVersion, titles: dict[str, str] | None = None) -> VersionOut:
        return cls(**v.__dict__, writer_title=(titles or {}).get(v.writer, ""))


class PadChatOut(BaseModel):
    id: str
    title: str
    mode: Literal["read", "edit"]
    on: bool


class PadCreate(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    body: str = Field(default="", max_length=MAX_PAD_BYTES)


class PadWrite(BaseModel):
    body: str = Field(max_length=MAX_PAD_BYTES)
    # The version the owner's editor opened: a pad a chat changed since is refused.
    base_version: int


class PadChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=48)
    top_lines: int | None = Field(default=None, ge=0, le=MAX_TOP_LINES)


class PadRestore(BaseModel):
    version: int


class PadUndo(BaseModel):
    version: int = Field(ge=2)


class PadClearMark(BaseModel):
    # Any line of the marked block to clear.
    line: int = Field(ge=1)
    base_version: int


class ChatPadOut(BaseModel):
    id: str
    name: str
    size: int
    top_lines: int
    mode: Literal["off", "read", "edit"]
    # What the top costs this chat each turn, in characters; 0 when it loads none.
    top_chars: int = 0


class ChatPadsOut(BaseModel):
    on: bool
    pads: list[ChatPadOut]


class ChatPadsSwitch(BaseModel):
    on: bool


class ChatPadMode(BaseModel):
    mode: Literal["off", "read", "edit"]


def _key(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"no such {what}") from exc


def _refused(exc: SharedPadError) -> HTTPException:
    status = 404 if isinstance(exc, SharedPadNotFound) else 409
    return HTTPException(status_code=status, detail=str(exc))


def _db(request: Request, principal: PrincipalDep):  # type: ignore[no-untyped-def]
    return scoped_session(request.app.state.session_maker, owner_pad_context(ctx_for(principal)))


def _diff(old: str, new: str, frm: int, to: int) -> str:
    changes = "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            f"version {frm}",
            f"version {to}",
            n=3,
        )
    )
    if len(changes) <= MAX_DIFF_CHARS:
        return changes
    cut = changes[:MAX_DIFF_CHARS].rsplit("\n", 1)[0]
    return cut + f"\n[the diff goes on for {len(changes) - len(cut)} more characters]\n"


@router.get("/shared-pads")
async def list_pads(
    request: Request, principal: PrincipalDep, deleted: bool = False, tasks: bool = False
) -> list[PadOut]:
    """Every live pad, newest change first; `deleted` the ones waiting to be brought back, and
    `tasks` the scheduled tasks' own pads."""
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        if deleted:
            await repo.purge_deleted(db)
        pads = await repo.list(db, deleted=deleted, tasks=tasks)
        titles = await repo.writer_titles(db, [p.last_writer for p in pads])
    return [PadOut.of(p, titles) for p in pads]


@router.post("/shared-pads", status_code=201)
async def create_pad(request: Request, principal: PrincipalDep, body: PadCreate) -> PadOut:
    """A new pad the owner made: Off in every chat until he gives it to one."""
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        try:
            pad_id = await repo.create(db, body.name, body.body, writer=OWNER)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        made = await repo.get(db, pad_id)
    assert made is not None
    return PadOut.of(made)


@router.get("/shared-pads/{pad_id}")
async def read_pad(
    request: Request,
    principal: PrincipalDep,
    pad_id: str,
    version: int | None = None,
    diff: int | None = None,
) -> PadTextOut:
    """A pad's text: as it stands, or one kept version; with `diff`, what changed from that
    version to it, as a unified diff."""
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        pad = await repo.get(db, key)
        if pad is None:
            raise HTTPException(status_code=404, detail="no such pad")
        at = pad.version if version is None else version
        found = await repo.text(db, key, at)
        old = await repo.body(db, key, diff) if diff is not None else None
    if found is None or (diff is not None and old is None):
        raise HTTPException(status_code=404, detail="no such version")
    body = found.body
    if old is None or diff is None:
        marks = [
            MarkOut(from_line=int(m["from"]), to=int(m["to"]), at=str(m["at"])) for m in found.marks
        ]
        return PadTextOut(id=pad_id, version=at, content=body, marks=marks)
    changes = await asyncio.to_thread(_diff, old, body, diff, at)
    return PadTextOut(id=pad_id, version=at, content=changes, diff_from=diff)


@router.put("/shared-pads/{pad_id}")
async def write_pad(
    request: Request, principal: PrincipalDep, pad_id: str, body: PadWrite
) -> PadOut:
    """The owner's own edit on the pad page, as a new version written `owner`."""
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        try:
            await repo.write(db, key, body.body, writer=OWNER, expect=body.base_version)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        pad = await repo.get(db, key)
    assert pad is not None
    return PadOut.of(pad)


@router.patch("/shared-pads/{pad_id}")
async def change_pad(
    request: Request, principal: PrincipalDep, pad_id: str, body: PadChange
) -> PadOut:
    """Rename a pad, or set how many of its top lines load into its chats."""
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        try:
            await repo.change(db, key, writer=OWNER, name=body.name, top_lines=body.top_lines)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        pad = await repo.get(db, key)
    if pad is None:
        raise HTTPException(status_code=404, detail="no such pad")
    return PadOut.of(pad)


@router.delete("/shared-pads/{pad_id}")
async def delete_pad(request: Request, principal: PrincipalDep, pad_id: str) -> PadOut:
    """Delete a pad: it leaves every chat and waits 30 days in Recently deleted."""
    return await _set_deleted(request, principal, pad_id, True)


@router.post("/shared-pads/{pad_id}/undelete")
async def undelete_pad(request: Request, principal: PrincipalDep, pad_id: str) -> PadOut:
    """Bring a deleted pad back, with the chats it had."""
    return await _set_deleted(request, principal, pad_id, False)


async def _set_deleted(
    request: Request, principal: PrincipalDep, pad_id: str, gone: bool
) -> PadOut:
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        try:
            await repo.change(db, key, writer=OWNER, deleted=gone)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        pad = await repo.get(db, key)
    assert pad is not None
    return PadOut.of(pad)


@router.get("/shared-pads/{pad_id}/versions")
async def pad_versions(request: Request, principal: PrincipalDep, pad_id: str) -> list[VersionOut]:
    """A pad's kept versions, newest first, each naming who made it."""
    key = _key(pad_id, "pad")
    async with _db(request, principal) as db:
        repo = SharedPadRepo()
        kept = await repo.history(db, key)
        titles = await repo.writer_titles(db, [v.writer for v in kept])
    if not kept:
        raise HTTPException(status_code=404, detail="no such pad")
    return [VersionOut.of(v, titles) for v in kept]


@router.post("/shared-pads/{pad_id}/undo")
async def undo_pad(request: Request, principal: PrincipalDep, pad_id: str, body: PadUndo) -> PadOut:
    """A receipt's Undo: take back that one version's change, keeping every later one."""
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        try:
            await repo.undo(db, key, body.version, writer=OWNER)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        pad = await repo.get(db, key)
    assert pad is not None
    return PadOut.of(pad)


@router.post("/shared-pads/{pad_id}/restore")
async def restore_pad(
    request: Request, principal: PrincipalDep, pad_id: str, body: PadRestore
) -> PadOut:
    """A kept version's text as the newest version; nothing is lost."""
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        try:
            await repo.restore(db, key, body.version, writer=OWNER)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        pad = await repo.get(db, key)
    assert pad is not None
    return PadOut.of(pad)


@router.post("/shared-pads/{pad_id}/clear-mark")
async def clear_mark(
    request: Request, principal: PrincipalDep, pad_id: str, body: PadClearMark
) -> PadOut:
    """The owner's Clear mark on one source block, as a new version; Restore brings it back."""
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        try:
            await repo.clear_mark(db, key, body.line, expect=body.base_version)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        pad = await repo.get(db, key)
    assert pad is not None
    return PadOut.of(pad)


@router.get("/shared-pads/{pad_id}/chats")
async def pad_chats(request: Request, principal: PrincipalDep, pad_id: str) -> list[PadChatOut]:
    """The chats given this pad, and whether each has pads switched on."""
    key = _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        if await repo.get(db, key) is None:
            raise HTTPException(status_code=404, detail="no such pad")
        chats = await repo.chats(db, key)
    return [PadChatOut(id=str(c.id), title=c.title, mode=c.mode, on=c.on) for c in chats]


async def _chat_pads(repo: SharedPadRepo, db, chat: uuid.UUID) -> ChatPadsOut:  # type: ignore[no-untyped-def]
    on = await repo.switch(db, chat)
    if on is None:
        raise HTTPException(status_code=404, detail="no such chat")
    grants = await repo.grants(db, chat)
    pads = await repo.list(db)
    tops: dict[uuid.UUID, int] = {}
    for p in pads:
        if p.top_lines and grants.get(p.id, "off") != "off":
            held = await repo.text(db, p.id)
            if held is not None:
                shown = pad_marks.top(held.body, held.marks, p.top_lines)
                tops[p.id] = min(len(shown), MAX_TOP_CHARS)
    return ChatPadsOut(
        on=on,
        pads=[
            ChatPadOut(
                id=str(p.id),
                name=p.name,
                size=p.size,
                top_lines=p.top_lines,
                mode=grants.get(p.id, "off"),
                top_chars=tops.get(p.id, 0),
            )
            for p in pads
        ],
    )


@router.get("/sessions/{session_id}/shared-pads")
async def chat_pads(request: Request, principal: PrincipalDep, session_id: str) -> ChatPadsOut:
    """A chat's Shared pads section: its switch, and every pad with its mode there."""
    chat = _key(session_id, "chat")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        return await _chat_pads(repo, db, chat)


@router.put("/sessions/{session_id}/shared-pads")
async def switch_chat_pads(
    request: Request, principal: PrincipalDep, session_id: str, body: ChatPadsSwitch
) -> ChatPadsOut:
    """Turn a chat's shared pads on or off; on gives every pad without a mode here Edit.
    Refused for a chat that may not hold them: not a root Jerv chat, read past `general`, or
    shared by a public link."""
    chat = _key(session_id, "chat")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        was = await repo.switch(db, chat)
        if was is None:
            raise HTTPException(status_code=404, detail="no such chat")
        try:
            await repo.set_switch(db, chat, body.on)
            if body.on and not was:
                # Turning pads on means using them: every pad starts at Edit (owner,
                # 2026-12-23). A Read already held here stands; Off is no row, so it
                # becomes Edit too.
                grants = await repo.grants(db, chat)
                for p in await repo.list(db):
                    if p.id not in grants:
                        await repo.set_grant(db, chat, p.id, "edit")
        except SharedPadError as exc:
            raise _refused(exc) from exc
        return await _chat_pads(repo, db, chat)


@router.put("/sessions/{session_id}/shared-pads/{pad_id}")
async def set_chat_pad(
    request: Request, principal: PrincipalDep, session_id: str, pad_id: str, body: ChatPadMode
) -> ChatPadsOut:
    """One pad's mode in one chat: Off, Read or Edit."""
    chat, key = _key(session_id, "chat"), _key(pad_id, "pad")
    repo = SharedPadRepo()
    async with _db(request, principal) as db:
        if await repo.switch(db, chat) is None or await repo.get(db, key) is None:
            raise HTTPException(status_code=404, detail="no such chat or pad")
        try:
            await repo.set_grant(db, chat, key, None if body.mode == "off" else body.mode)
        except SharedPadError as exc:
            raise _refused(exc) from exc
        return await _chat_pads(repo, db, chat)


class TaskPadOut(BaseModel):
    on: bool
    pad: PadOut | None


async def ensure_task_pad(
    request: Request, principal: PrincipalDep, task_id: str, title: str
) -> None:
    """Make a task's own pad the first time its switch is saved on; the tasks routes call this,
    so the owner can open it before the task's first run."""
    async with _db(request, principal) as db:
        await SharedPadRepo().ensure_task_pad(db, _key(task_id, "task"), title)


@router.get("/tasks/{task_id}/pad")
async def task_pad(request: Request, principal: PrincipalDep, task_id: str) -> TaskPadOut:
    """A task's own pad and its switch: the pad is null until the switch was first on, and
    stays when it goes off. Its text, history and restore are the shared-pad routes by its id."""
    key = _key(task_id, "task")
    task = await request.app.state.task_repo.get(ctx_for(principal), task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="no such task")
    async with _db(request, principal) as db:
        held = await SharedPadRepo().task_pad(db, key)
    on = task.agent == "jerv" and task.allowances.task_pad
    live = held is not None and held.deleted_at is None
    return TaskPadOut(on=on, pad=PadOut.of(held) if live and held is not None else None)
