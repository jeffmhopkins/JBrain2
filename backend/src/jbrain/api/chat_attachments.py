"""Chat-turn attachments API (Stage-2 attachments): pre-upload the image/PDF/text a
user drags into a Full Brain chat, then reference the returned ids when the turn is
sent (Wave 2). Owner-only — chat is an owner surface.

Upload links a file to the SESSION and stamps it with a firewall domain computed from
the session's scopes (agent.attachments.domain_for_session). Download/delete go through
a DISTINCT `/chat-attachments` prefix so they never collide with note attachments'
`/attachments/{id}` nor with the `/sessions/{session_id}` param routes.
"""

from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from starlette.datastructures import UploadFile as StarletteUploadFile

from jbrain.agent.agents import CREW_ONLY_PERSONAS, runs_in_agent_loop
from jbrain.agent.attachments import (
    AttachmentInfo,
    TurnAttachmentRepo,
    domain_for_session,
    is_allowed_media_type,
)
from jbrain.agent.casttools import MEDIA_MAX_BYTES
from jbrain.agent.session import AgentSessionInfo, AgentSessionRepo
from jbrain.analysis.clarify import NOTE_CONVERSE_AGENT
from jbrain.api.blob_cache import blob_file
from jbrain.api.deps import PrincipalDep, SettingsDep, owner_only
from jbrain.api.notes import MAX_ATTACHMENT_BYTES, ctx_for
from jbrain.api.pdf_pages import PdfLayoutOut, layout_response, page_response
from jbrain.api.small_versions import small_response
from jbrain.coder.sessions import UPLOAD_MAX_BYTES
from jbrain.db.session import SessionContext
from jbrain.llm.providers import supports_vision_for_spec
from jbrain.llm.router import box_default_spec, context_window_for_spec, spec_on_engine
from jbrain.settings_store import SqlSettingsStore
from jbrain.storage import BlobStore


def get_turn_attachments(request: Request) -> TurnAttachmentRepo:
    return cast(TurnAttachmentRepo, request.app.state.turn_attachments)


def get_agent_sessions(request: Request) -> AgentSessionRepo:
    return cast(AgentSessionRepo, request.app.state.agent_sessions)


def get_blob_store(request: Request) -> BlobStore:
    return cast(BlobStore, request.app.state.blob_store)


def get_settings_store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


TurnAttachmentsDep = Annotated[TurnAttachmentRepo, Depends(get_turn_attachments)]
AgentSessionsDep = Annotated[AgentSessionRepo, Depends(get_agent_sessions)]
BlobStoreDep = Annotated[BlobStore, Depends(get_blob_store)]
SettingsStoreDep = Annotated[SqlSettingsStore, Depends(get_settings_store)]


class AttachmentOut(BaseModel):
    id: str
    filename: str
    media_type: str
    size_bytes: int
    has_extracts: bool = False
    has_description: bool = False
    shelved: bool = False
    # A standing task's copy, handed to its run read only: the shelf tags it as the task's,
    # not as something the owner sent, while it waits for the run's turn to hold it.
    from_task: bool = False


def _out(att: AttachmentInfo) -> AttachmentOut:
    return AttachmentOut(
        id=att.id,
        filename=att.filename,
        media_type=att.media_type,
        size_bytes=att.size_bytes,
        has_extracts=att.has_extracts,
        has_description=att.has_description,
        shelved=att.shelved,
        from_task=att.from_task is not None,
    )


# A shelved file is never decoded for the model, only handed to a tool by key, so it may be as
# big as the biggest file a tool reads into memory (casttools.MEDIA_MAX_BYTES).
SHELF_MAX_BYTES = MEDIA_MAX_BYTES
# What a multipart envelope adds around the file: boundaries and the part's headers.
_FORM_SLACK = 64 * 1024
# A shelf upload leaves at least this much of the blob volume free, since notes, recordings
# and renders share it.
SHELF_FREE_FLOOR_BYTES = 2 * 1024 * 1024 * 1024
# Unsent files a chat may hold at once: each is a line in the next turn.
SHELF_MAX_PENDING = 30
_CHUNK = 1024 * 1024


# Owner-only, like the sessions router. Two routers in one module: chat uploads hang
# off the session (so the path mirrors note attachments), while get/delete-by-id live
# under their own prefix to avoid the collisions noted above.
sessions_router = APIRouter(prefix="/sessions", dependencies=[Depends(owner_only)])
router = APIRouter(prefix="/chat-attachments", dependencies=[Depends(owner_only)])


async def store_attachment(
    repo: TurnAttachmentRepo,
    blobs: BlobStore,
    owner_ctx: SessionContext,
    info: AgentSessionInfo,
    data: bytes,
    filename: str,
    media_type: str,
) -> AttachmentInfo:
    """Store already-checked bytes as a file attached to the chat `info`. Shared with the
    debug console's turn route, so a file it attaches is filed exactly as an upload is."""
    # The firewall scope is the session's, decided here (security choice, Decision 1).
    domain_code = domain_for_session(info.domain_scopes)
    # Write under the session's narrowed firewall so the insert's WITH CHECK can never
    # stamp a domain the session can't reach.
    ctx = await repo.session_read_context(owner_ctx, info.id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="session not found")
    digest = await blobs.put(data)
    return await repo.add(
        ctx,
        info.id,
        sha256=digest,
        filename=filename,
        media_type=media_type,
        size_bytes=len(data),
        domain_code=domain_code,
    )


@sessions_router.post("/{session_id}/attachments", status_code=201)
async def upload_chat_attachment(
    session_id: str,
    file: UploadFile,
    principal: PrincipalDep,
    repo: TurnAttachmentsDep,
    sessions: AgentSessionsDep,
    blobs: BlobStoreDep,
) -> AttachmentOut:
    media_type = file.content_type or "application/octet-stream"
    owner_ctx = ctx_for(principal)
    info = await sessions.get(owner_ctx, session_id)
    if info is None:
        raise HTTPException(status_code=404, detail="session not found")
    cap = MAX_ATTACHMENT_BYTES
    if not runs_in_agent_loop(info.agent):
        # A Coder chat's files go into its sandbox as they are, for the agent's own
        # tools, so any type will do; one it has no name for is stored as plain bytes,
        # so the download route never serves it as something a browser would run.
        cap = UPLOAD_MAX_BYTES
        if not is_allowed_media_type(media_type):
            media_type = "application/octet-stream"
    # Only the conversion-allowlist types may be stored: anything else has no
    # chat-send conversion path, so reject it at the door (shared allowlist).
    elif not is_allowed_media_type(media_type):
        raise HTTPException(status_code=415, detail=f"unsupported media type: {media_type}")
    data = await file.read(cap + 1)
    if len(data) > cap:
        raise HTTPException(status_code=413, detail="attachment too large")
    att = await store_attachment(
        repo, blobs, owner_ctx, info, data, file.filename or "attachment", media_type
    )
    return _out(att)


@sessions_router.post("/{session_id}/shelf", status_code=201)
async def shelve_chat_file(
    session_id: str,
    request: Request,
    principal: PrincipalDep,
    repo: TurnAttachmentsDep,
    sessions: AgentSessionsDep,
    blobs: BlobStoreDep,
) -> AttachmentOut:
    """Put a file on the chat's Artifacts shelf without sending it. Jerv's next turn is told
    its key, name, kind and size (`attachment_content.shelf_note`) and nothing more, so a long
    video costs the conversation one line.

    The body is parsed here rather than by an `UploadFile` parameter, which would spool a body
    of any size to disk before this could look at it: the declared length is checked first,
    then counted again as the file is copied into the blob store. The parser still spools the
    accepted part to a temp file, so a file briefly takes its size twice."""
    owner_ctx = ctx_for(principal)
    info = await sessions.get(owner_ctx, session_id)
    if info is None:
        raise HTTPException(status_code=404, detail="session not found")
    # A Coder chat has no shelf; a note's thread files belong to the note; a builder never
    # takes an owner turn, so a file shelved there would wait forever.
    if (
        not runs_in_agent_loop(info.agent)
        or info.agent == NOTE_CONVERSE_AGENT
        or info.agent in CREW_ONLY_PERSONAS
    ):
        raise HTTPException(status_code=409, detail="this chat has no Artifacts shelf")
    declared = request.headers.get("content-length")
    if declared is None or not declared.isdigit():
        raise HTTPException(status_code=411, detail="a length is required")
    if int(declared) > SHELF_MAX_BYTES + _FORM_SLACK:
        raise HTTPException(status_code=413, detail="file too large")
    if blobs.free_bytes() - int(declared) < SHELF_FREE_FLOOR_BYTES:
        raise HTTPException(status_code=507, detail="the box is short of disk space")
    ctx = await repo.session_read_context(owner_ctx, info.id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="session not found")
    if len(await repo.pending_shelf(ctx, info.id)) >= SHELF_MAX_PENDING:
        raise HTTPException(
            status_code=409, detail="the shelf holds enough unsent files; send a message first"
        )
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
        att = await repo.add(
            ctx,
            info.id,
            sha256=digest,
            filename=file.filename or "file",
            media_type=media_type,
            size_bytes=size,
            domain_code=domain_for_session(info.domain_scopes),
            shelved=True,
        )
    return _out(att)


@sessions_router.get("/{session_id}/shelf")
async def pending_shelf(
    session_id: str, principal: PrincipalDep, repo: TurnAttachmentsDep
) -> list[AttachmentOut]:
    """The files shelved since the chat's last turn, which no message holds yet."""
    ctx = await repo.session_read_context(ctx_for(principal), session_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="session not found")
    return [_out(a) for a in await repo.pending_shelf(ctx, session_id)]


@router.get("/{attachment_id}")
async def download_chat_attachment(
    attachment_id: str,
    request: Request,
    principal: PrincipalDep,
    repo: TurnAttachmentsDep,
    blobs: BlobStoreDep,
) -> Response:
    info = await repo.get(ctx_for(principal), attachment_id)
    if info is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    # A file jerv saved from the web (`save_file`) is a site's bytes: `blob_file` sends
    # nosniff, so a browser takes the stored type as given. An attachment's sha is set once.
    return blob_file(
        request,
        blobs.path_for(info.sha256),
        info.sha256,
        media_type=info.media_type,
        immutable=True,
        filename=info.filename,
    )


@router.get("/{attachment_id}/small/{width}")
async def chat_attachment_small(
    attachment_id: str,
    width: int,
    request: Request,
    principal: PrincipalDep,
    repo: TurnAttachmentsDep,
    blobs: BlobStoreDep,
) -> Response:
    """The small version a chat or the Artifacts dock shows of a photo or a video upload,
    found under the same RLS-scoped lookup as the file itself."""
    info = await repo.get(ctx_for(principal), attachment_id)
    if info is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    return await small_response(request, blobs, info.sha256, info.media_type, width)


@router.get("/{attachment_id}/pdf")
async def chat_attachment_pdf_layout(
    attachment_id: str,
    request: Request,
    principal: PrincipalDep,
    repo: TurnAttachmentsDep,
    blobs: BlobStoreDep,
) -> PdfLayoutOut:
    """A PDF's page count and page shapes, for the app's viewer, under the same RLS-scoped
    lookup as the file itself."""
    info = await repo.get(ctx_for(principal), attachment_id)
    if info is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    return await layout_response(request, blobs, info.sha256, info.media_type)


@router.get("/{attachment_id}/pdf/{page}/{width}")
async def chat_attachment_pdf_page(
    attachment_id: str,
    page: int,
    width: int,
    request: Request,
    principal: PrincipalDep,
    repo: TurnAttachmentsDep,
    blobs: BlobStoreDep,
) -> Response:
    """One page of a PDF as a picture (from 1), found under the file's own RLS-scoped lookup."""
    info = await repo.get(ctx_for(principal), attachment_id)
    if info is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    return await page_response(request, blobs, info.sha256, info.media_type, page, width)


@router.get("/{attachment_id}/thumb/{thumb_id}")
async def chat_attachment_thumb(
    attachment_id: str,
    thumb_id: str,
    principal: PrincipalDep,
    repo: TurnAttachmentsDep,
    blobs: BlobStoreDep,
) -> FileResponse:
    """A frame thumbnail from the cached analyze_video result. `thumb_id` (a blob sha)
    is validated against THIS attachment's stored frame list under the domain firewall
    (repo.frame_thumb is RLS-scoped), so a raw blob is never served by sha — that would
    cross the firewall (invariant #3)."""
    sha = await repo.frame_thumb(ctx_for(principal), attachment_id, thumb_id)
    if sha is None:
        raise HTTPException(status_code=404, detail="thumbnail not found")
    # Frames are always JPEG (jbrain.media downscales to JPEG); cache hard — a blob
    # sha is immutable content.
    return FileResponse(
        blobs.path_for(sha),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.delete("/{attachment_id}", status_code=204)
async def delete_chat_attachment(
    attachment_id: str, principal: PrincipalDep, repo: TurnAttachmentsDep
) -> None:
    if await repo.remove(ctx_for(principal), attachment_id) is None:
        raise HTTPException(status_code=404, detail="attachment not found")


class ChatCapabilities(BaseModel):
    # Whether the model the agent.turn task resolves to can accept images — the PWA
    # gates the attach-image affordance on it. A model capability, not per-session.
    supports_vision: bool
    # Whether the agent can analyze an attached image by id (the analyze_image tool is
    # wired) — the PWA's OTHER reason to offer the paperclip on a text-only agent
    # model. This replaced `can_edit_images` when the agent-side edit tools were
    # removed (2026-08 — the Images launcher owns ComfyUI): the edit flag went
    # hardcoded-False and silently took the research paperclip with it, because the
    # composer's fallback was gated on the dead flag rather than the capability that
    # survived. (jerv's edit_image returned 2026-12-13 on the klein render core; it edits
    # an attachment by id, so this capability still covers it and no edit flag is needed.)
    can_analyze_images: bool
    # The agent.turn model's total context window — the meter's denominator. Sent here
    # so the composer can show the (near-empty) meter in a fresh session, before the
    # first turn's usage event reports the live figure. A model capability, not
    # per-session.
    context_window: int


capabilities_router = APIRouter(prefix="/chat", dependencies=[Depends(owner_only)])


@capabilities_router.get("/capabilities")
async def chat_capabilities(
    request: Request, principal: PrincipalDep, settings: SettingsDep, store: SettingsStoreDep
) -> ChatCapabilities:
    """Whether the agent.turn model supports vision, after live per-task overrides —
    so the chat composer offers image upload only when the model can read it — and
    whether analyze_image is wired, the paperclip's other justification."""
    ctx = ctx_for(principal)
    overrides = await store.llm_task_overrides(ctx)
    default = box_default_spec(settings)
    spec = (overrides.get("agent.turn") or {}).get("spec") or default
    # The model the turn will RUN on: a pick Gufo does not serve is remapped (or falls back to
    # the default), so the paperclip and the meter describe that model.
    engine = await store.llm_local_engine_effective(ctx)
    spec = spec_on_engine(spec, engine, default)
    return ChatCapabilities(
        supports_vision=supports_vision_for_spec(settings, spec, engine),
        # Set at startup from the tool registry's actual handler set (main.py) —
        # reported rather than assumed, so a box whose analyze wiring ever regains a
        # gate degrades the paperclip honestly instead of offering a dead attach.
        can_analyze_images=bool(getattr(request.app.state, "chat_can_analyze_images", False)),
        context_window=context_window_for_spec(spec, engine),
    )
