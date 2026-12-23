"""/api/tasks/{id}/attachments — the files a standing task hands every run
(docs/plans/TASK_ATTACHMENTS_PLAN.md). Owner-only, like the rest of /api/tasks.

Every write takes the owner's unscoped context, the only one the table lets write. A file is
stamped with the firewall it came from (an upload with the task's own, as a chat upload is
stamped from its chat), and the task may hold only what its runs can read.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile as StarletteUploadFile

from jbrain.agent.artifact_labels import chat_artifacts
from jbrain.agent.attachments import domain_for_session, is_allowed_media_type
from jbrain.agent.kept_artifacts import KeptArtifactRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.api.chat_attachments import (
    SHELF_FREE_FLOOR_BYTES,
    SHELF_MAX_BYTES,
    AgentSessionsDep,
    BlobStoreDep,
    TurnAttachmentsDep,
)
from jbrain.api.deps import owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.tasks import OwnerDep, get_task_repo, get_task_runs
from jbrain.db.session import SessionContext
from jbrain.storage import BlobStore
from jbrain.tasks.attachments import (
    COPYABLE_PREFIXES,
    MAX_PER_TASK,
    ArtifactCopier,
    AttachError,
    FileCopy,
    TaskAttachmentInfo,
    TaskAttachmentRepo,
    allowed_domains,
    is_text,
    run_scopes,
)
from jbrain.tasks.repo import TaskInfo

router = APIRouter(dependencies=[Depends(owner_only)])

# What a multipart envelope adds around the file: boundaries and the part's headers.
_FORM_SLACK = 64 * 1024
_CHUNK = 1024 * 1024
# The runs whose artifacts the picker offers first, newest first.
_PICKER_RUNS = 8


def get_task_attachments(request: Request) -> TaskAttachmentRepo:
    return cast(TaskAttachmentRepo, request.app.state.task_attachments)


def get_artifact_copier(request: Request) -> ArtifactCopier:
    return cast(ArtifactCopier, request.app.state.artifact_copier)


def get_kept(request: Request) -> KeptArtifactRepo:
    return cast(KeptArtifactRepo, request.app.state.kept_artifacts)


def get_transcript(request: Request) -> AgentTranscript:
    return cast(AgentTranscript, request.app.state.agent_transcript)


RepoDep = Annotated[TaskAttachmentRepo, Depends(get_task_attachments)]
CopierDep = Annotated[ArtifactCopier, Depends(get_artifact_copier)]
KeptDep = Annotated[KeptArtifactRepo, Depends(get_kept)]


class TaskAttachmentOut(BaseModel):
    id: str
    name: str
    note: str
    read_at_start: bool
    filename: str
    media_type: str
    size_bytes: int
    # Text, so it may be read at the start of a run.
    is_text: bool
    source: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, a: TaskAttachmentInfo) -> TaskAttachmentOut:
        return cls(
            id=a.id,
            name=a.name,
            note=a.note,
            read_at_start=a.read_at_start,
            filename=a.filename,
            media_type=a.media_type,
            size_bytes=a.size_bytes,
            is_text=is_text(a.media_type),
            source=a.source,
            created_at=a.created_at,
            updated_at=a.updated_at,
        )


class AttachmentPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)
    read_at_start: bool | None = None


class PickItem(BaseModel):
    """One thing picked in the picker: a chat's artifact by key, or a Kept shelf entry."""

    chat_id: str | None = None
    key: str | None = None
    kept_id: str | None = None


class PickBody(BaseModel):
    items: list[PickItem] = Field(min_length=1, max_length=MAX_PER_TASK)


class Refused(BaseModel):
    ref: str
    why: str


class PickOut(BaseModel):
    added: list[TaskAttachmentOut]
    refused: list[Refused]


class ReorderBody(BaseModel):
    ids: list[str] = Field(max_length=MAX_PER_TASK)


class AttachableItem(BaseModel):
    key: str
    kind: str
    title: str
    # False when the task's runs can't read it (a health chat's file for a Jerv task).
    allowed: bool
    kept_id: str | None = None


class AttachableGroup(BaseModel):
    chat_id: str | None
    title: str
    at: datetime | None
    items: list[AttachableItem]


async def _task(request: Request, owner: SessionContext, task_id: str) -> TaskInfo:
    try:
        task = await get_task_repo(request).get(owner, task_id)
    except ValueError:
        task = None
    if task is None:
        raise HTTPException(status_code=404, detail="no such task")
    return task


def _allowed(task: TaskInfo) -> frozenset[str]:
    return allowed_domains(task.agent, task.domain_scopes)


def _refuse_domain(task: TaskInfo, copy: FileCopy) -> None:
    if copy.domain_code not in _allowed(task):
        raise AttachError("this task's runs can't read that file (it is behind another firewall)")


@router.get("/tasks/{task_id}/attachments")
async def list_attachments(
    request: Request, principal: OwnerDep, repo: RepoDep, task_id: str
) -> list[TaskAttachmentOut]:
    owner = ctx_for(principal)
    await _task(request, owner, task_id)
    return [TaskAttachmentOut.of(a) for a in await repo.list(owner, task_id)]


async def _receive(request: Request, blobs: BlobStore) -> tuple[str, str, str, int]:
    """Stream one uploaded file into the blob store: its digest, name, type and size. The
    declared length is checked before the body is read, and counted again as it is copied,
    as the chat shelf's upload does."""
    declared = request.headers.get("content-length")
    if declared is None or not declared.isdigit():
        raise HTTPException(status_code=411, detail="a length is required")
    if int(declared) > SHELF_MAX_BYTES + _FORM_SLACK:
        raise HTTPException(status_code=413, detail="file too large")
    if blobs.free_bytes() - int(declared) < SHELF_FREE_FLOOR_BYTES:
        raise HTTPException(status_code=507, detail="the box is short of disk space")
    async with request.form(max_files=1, max_fields=1) as form:
        file = form.get("file")
        if not isinstance(file, StarletteUploadFile):
            raise HTTPException(status_code=422, detail="no file")
        media_type = file.content_type or "application/octet-stream"
        if not is_allowed_media_type(media_type):
            raise HTTPException(status_code=415, detail=f"unsupported media type: {media_type}")
        size = 0

        async def chunks() -> AsyncIterator[bytes]:
            nonlocal size
            while chunk := await file.read(_CHUNK):
                size += len(chunk)
                if size > SHELF_MAX_BYTES:
                    raise HTTPException(status_code=413, detail="file too large")
                yield chunk

        digest = await blobs.put_stream(chunks())
        return digest, file.filename or "file", media_type, size


@router.post("/tasks/{task_id}/attachments", status_code=201)
async def upload_attachment(
    request: Request, principal: OwnerDep, repo: RepoDep, blobs: BlobStoreDep, task_id: str
) -> TaskAttachmentOut:
    owner = ctx_for(principal)
    task = await _task(request, owner, task_id)
    if len(await repo.list(owner, task_id)) >= MAX_PER_TASK:
        raise HTTPException(status_code=409, detail=f"a task holds at most {MAX_PER_TASK}")
    digest, filename, media_type, size = await _receive(request, blobs)
    copy = FileCopy(
        sha256=digest,
        filename=filename,
        media_type=media_type,
        size_bytes=size,
        # Stamped as a chat upload is, from the scopes its runs read under.
        domain_code=domain_for_session(run_scopes(task.agent, task.domain_scopes)),
        title=filename.rsplit(".", 1)[0] if "." in filename else filename,
    )
    try:
        added = await repo.add(owner, task_id, copy, source={"from": "upload"})
    except AttachError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return TaskAttachmentOut.of(added)


@router.post("/tasks/{task_id}/attachments/from-artifacts", status_code=201)
async def attach_from_artifacts(
    request: Request,
    principal: OwnerDep,
    repo: RepoDep,
    copier: CopierDep,
    kept: KeptDep,
    sessions: AgentSessionsDep,
    task_id: str,
    body: PickBody,
) -> PickOut:
    """Copy what the owner picked. Each item is copied or refused on its own, so one gone
    artifact doesn't cost the rest."""
    owner = ctx_for(principal)
    task = await _task(request, owner, task_id)
    added: list[TaskAttachmentOut] = []
    refused: list[Refused] = []
    for item in body.items:
        ref = item.key or item.kept_id or ""
        try:
            if item.kept_id:
                try:
                    entry = await kept.get(owner, item.kept_id)
                except ValueError:
                    entry = None
                if entry is None:
                    raise AttachError("that's no longer on the Kept shelf")
                copy = await copier.from_kept(owner, entry)
                source = {"from": "kept", "chat_title": entry.chat_title, "key": entry.key}
            elif item.chat_id and item.key:
                copy = await copier.from_chat(owner, item.chat_id, item.key)
                info = await sessions.get(owner, item.chat_id)
                source = {
                    "from": "chat",
                    "chat_id": item.chat_id,
                    "chat_title": info.title if info else "",
                    "key": item.key,
                }
            else:
                raise AttachError("pick a chat's artifact or a Kept one")
            _refuse_domain(task, copy)
            source["title"] = copy.title
            added.append(TaskAttachmentOut.of(await repo.add(owner, task_id, copy, source=source)))
        except (AttachError, ValueError) as exc:
            refused.append(Refused(ref=ref, why=str(exc) or "that can't be attached"))
    return PickOut(added=added, refused=refused)


class ChatTaskOut(BaseModel):
    task_id: str
    name: str
    count: int


class AddToTaskBody(BaseModel):
    key: str = Field(min_length=1, max_length=200)


async def _chat_task(request: Request, owner: SessionContext, session_id: str) -> TaskInfo | None:
    try:
        task_id = await get_task_runs(request).task_for_session(owner, session_id)
    except ValueError:
        return None
    if task_id is None:
        return None
    try:
        return await get_task_repo(request).get(owner, task_id)
    except ValueError:
        return None


@router.get("/sessions/{session_id}/task")
async def chat_task(
    request: Request, principal: OwnerDep, repo: RepoDep, session_id: str
) -> ChatTaskOut:
    """The task a run's chat belongs to, so its shelf can offer *Add to the task*. A chat no
    task opened is a 404: the shelf then offers nothing."""
    owner = ctx_for(principal)
    task = await _chat_task(request, owner, session_id)
    if task is None:
        raise HTTPException(status_code=404, detail="no task opened this chat")
    return ChatTaskOut(task_id=task.id, name=task.name, count=len(await repo.list(owner, task.id)))


@router.post("/sessions/{session_id}/add-to-task", status_code=201)
async def add_to_task(
    request: Request,
    principal: OwnerDep,
    repo: RepoDep,
    copier: CopierDep,
    sessions: AgentSessionsDep,
    session_id: str,
    body: AddToTaskBody,
) -> TaskAttachmentOut:
    """Copy one of a run's artifacts into the task that ran it (a video a run made becomes the
    next run's reference), by the same rules as the picker."""
    owner = ctx_for(principal)
    task = await _chat_task(request, owner, session_id)
    if task is None:
        raise HTTPException(status_code=404, detail="no task opened this chat")
    try:
        copy = await copier.from_chat(owner, session_id, body.key)
        _refuse_domain(task, copy)
        info = await sessions.get(owner, session_id)
        source = {
            "from": "chat",
            "chat_id": session_id,
            "chat_title": info.title if info else "",
            "key": body.key,
            "title": copy.title,
        }
        added = await repo.add(owner, task.id, copy, source=source)
    except (AttachError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc) or "that can't be attached") from None
    return TaskAttachmentOut.of(added)


@router.patch("/tasks/{task_id}/attachments/{aid}")
async def patch_attachment(
    request: Request,
    principal: OwnerDep,
    repo: RepoDep,
    task_id: str,
    aid: str,
    body: AttachmentPatch,
) -> TaskAttachmentOut:
    owner = ctx_for(principal)
    await _task(request, owner, task_id)
    try:
        updated = await repo.update(
            owner,
            task_id,
            aid,
            name=body.name,
            note=body.note,
            read_at_start=body.read_at_start,
        )
    except AttachError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError:
        updated = None
    if updated is None:
        raise HTTPException(status_code=404, detail="no such attachment")
    return TaskAttachmentOut.of(updated)


@router.put("/tasks/{task_id}/attachments/{aid}/file")
async def replace_attachment_file(
    request: Request,
    principal: OwnerDep,
    repo: RepoDep,
    blobs: BlobStoreDep,
    task_id: str,
    aid: str,
) -> TaskAttachmentOut:
    """Replace the file, keeping its name, note and place."""
    owner = ctx_for(principal)
    task = await _task(request, owner, task_id)
    try:
        current = await repo.get(owner, task_id, aid)
    except ValueError:
        current = None
    if current is None:
        raise HTTPException(status_code=404, detail="no such attachment")
    digest, filename, media_type, size = await _receive(request, blobs)
    copy = FileCopy(
        sha256=digest,
        filename=filename,
        media_type=media_type,
        size_bytes=size,
        domain_code=domain_for_session(run_scopes(task.agent, task.domain_scopes)),
        title=current.name,
    )
    try:
        updated = await repo.replace_file(owner, task_id, aid, copy, {"from": "upload"})
    except AttachError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="no such attachment")
    return TaskAttachmentOut.of(updated)


@router.post("/tasks/{task_id}/attachments/reorder", status_code=204)
async def reorder_attachments(
    request: Request, principal: OwnerDep, repo: RepoDep, task_id: str, body: ReorderBody
) -> None:
    owner = ctx_for(principal)
    await _task(request, owner, task_id)
    try:
        await repo.reorder(owner, task_id, body.ids)
    except ValueError:
        raise HTTPException(status_code=422, detail="not an attachment id") from None


@router.delete("/tasks/{task_id}/attachments/{aid}", status_code=204)
async def remove_attachment(
    request: Request, principal: OwnerDep, repo: RepoDep, task_id: str, aid: str
) -> None:
    owner = ctx_for(principal)
    await _task(request, owner, task_id)
    try:
        gone = await repo.remove(owner, task_id, aid)
    except ValueError:
        gone = False
    if not gone:
        raise HTTPException(status_code=404, detail="no such attachment")


@router.get("/tasks/{task_id}/attachments/{aid}/file")
async def attachment_file(
    request: Request,
    principal: OwnerDep,
    repo: RepoDep,
    blobs: BlobStoreDep,
    task_id: str,
    aid: str,
) -> FileResponse:
    owner = ctx_for(principal)
    await _task(request, owner, task_id)
    try:
        a = await repo.get(owner, task_id, aid)
    except ValueError:
        a = None
    if a is None:
        raise HTTPException(status_code=404, detail="no such attachment")
    # A file may be a site's bytes: never let a browser sniff it into something it runs.
    return FileResponse(
        blobs.path_for(a.sha256),
        media_type=a.media_type or "application/octet-stream",
        filename=a.filename or "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/tasks/{task_id}/attachable")
async def attachable(
    request: Request,
    principal: OwnerDep,
    sessions: AgentSessionsDep,
    turn_files: TurnAttachmentsDep,
    kept: KeptDep,
    task_id: str,
    source: Annotated[str, Query(alias="from", pattern="^(runs|kept|chat)$")] = "runs",
    chat: str | None = None,
) -> list[AttachableGroup]:
    """What the picker offers: this task's recent runs (each run's chat a group), the Kept
    shelf, or one chat the owner chose from All chats."""
    owner = ctx_for(principal)
    task = await _task(request, owner, task_id)
    allowed = _allowed(task)
    if source == "kept":
        items = [
            AttachableItem(
                key=k.key,
                kind=k.kind,
                title=k.name or k.title or k.filename,
                allowed=k.domain_code in allowed,
                kept_id=k.id,
            )
            for k in await kept.list(owner)
            if k.key.startswith(COPYABLE_PREFIXES)
        ]
        return [AttachableGroup(chat_id=None, title="Kept", at=None, items=items)]
    if source == "chat":
        if not chat:
            raise HTTPException(status_code=422, detail="which chat?")
        chats: list[tuple[str, datetime | None]] = [(chat, None)]
    else:
        runs = await get_task_runs(request).list_for_task(owner, task_id, limit=_PICKER_RUNS)
        chats = [(r.session_id, r.started_at) for r in runs if r.session_id]
    groups: list[AttachableGroup] = []
    for chat_id, at in chats:
        try:
            info = await sessions.get(owner, chat_id)
            ctx = await turn_files.session_read_context(owner, chat_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="no such chat") from None
        if info is None or ctx is None:
            continue
        domain = domain_for_session(info.domain_scopes)
        turns = await get_transcript(request).load(ctx, chat_id)
        items = []
        for a in chat_artifacts(turns):
            if not a.key.startswith(COPYABLE_PREFIXES):
                continue
            items.append(
                AttachableItem(key=a.key, kind=a.kind, title=a.title, allowed=domain in allowed)
            )
        groups.append(
            AttachableGroup(
                chat_id=chat_id, title=info.title, at=at or info.created_at, items=items
            )
        )
    return groups
