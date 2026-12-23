"""The Kept shelf's routes: what the owner tagged Keep, saved when its chat was deleted
(docs/archive/CHAT_PANEL_TABS_PLAN.md W3). Owner only; every read is RLS-scoped, so a kept file
from a medical chat is read under the medical firewall like the chat it came from."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from jbrain.agent.kept_artifacts import Kept, KeptArtifactRepo
from jbrain.api.blob_cache import blob_file
from jbrain.api.chat_attachments import BlobStoreDep
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.small_versions import small_response

router = APIRouter(prefix="/kept", dependencies=[Depends(owner_only)])


def get_kept(request: Request) -> KeptArtifactRepo:
    return cast(KeptArtifactRepo, request.app.state.kept_artifacts)


KeptDep = Annotated[KeptArtifactRepo, Depends(get_kept)]


class KeptOut(BaseModel):
    id: str
    key: str
    kind: str
    title: str
    name: str
    note: str
    role: str
    chat_title: str
    # The card the chat showed it with; null for a plain upload, which `has_file` serves.
    view: dict[str, Any] | None
    has_file: bool
    filename: str
    media_type: str
    size_bytes: int
    kept_at: datetime

    @classmethod
    def of(cls, k: Kept) -> KeptOut:
        return cls(
            id=k.id,
            key=k.key,
            kind=k.kind,
            title=k.title,
            name=k.name,
            note=k.note,
            role=k.role,
            chat_title=k.chat_title,
            view=k.view,
            has_file=bool(k.sha256),
            filename=k.filename,
            media_type=k.media_type,
            size_bytes=k.size_bytes,
            kept_at=k.kept_at,
        )


@router.get("")
async def list_kept(principal: PrincipalDep, repo: KeptDep) -> list[KeptOut]:
    return [KeptOut.of(k) for k in await repo.list(ctx_for(principal))]


@router.get("/{kept_id}/file")
async def kept_file(
    kept_id: str, request: Request, principal: PrincipalDep, repo: KeptDep, blobs: BlobStoreDep
) -> Response:
    k = await _one(repo, principal, kept_id)
    if not k.sha256:
        raise HTTPException(status_code=404, detail="no file kept")
    # A saved web file is a site's bytes: `blob_file` sends nosniff, so a browser never sniffs
    # it into something it runs. A kept row's file is set once.
    return blob_file(
        request,
        blobs.path_for(k.sha256),
        k.sha256,
        media_type=k.media_type or "application/octet-stream",
        immutable=True,
        # Always a name, so the file downloads rather than renders on the app's own origin.
        filename=k.filename or "kept-file",
    )


@router.get("/{kept_id}/small/{width}")
async def kept_small(
    kept_id: str,
    width: int,
    request: Request,
    principal: PrincipalDep,
    repo: KeptDep,
    blobs: BlobStoreDep,
) -> Response:
    """The shelf tile's small version of a kept photo or video."""
    k = await _one(repo, principal, kept_id)
    if not k.sha256:
        raise HTTPException(status_code=404, detail="no file kept")
    return await small_response(request, blobs, k.sha256, k.media_type, width)


@router.delete("/{kept_id}", status_code=204)
async def remove_kept(kept_id: str, principal: PrincipalDep, repo: KeptDep) -> None:
    """Take it off the shelf."""
    await _one(repo, principal, kept_id)
    await repo.remove(ctx_for(principal), [kept_id])


async def _one(repo: KeptArtifactRepo, principal: Any, kept_id: str) -> Kept:
    try:
        k = await repo.get(ctx_for(principal), kept_id)
    except ValueError:
        k = None
    if k is None:
        raise HTTPException(status_code=404, detail="not on the Kept shelf")
    return k
