"""The box-wide widget library's routes (WIDGETS_PLAN.md, "Widget library").

Owner-only, and read under the owner's whole context. A save is the owner's tap on Dave's save
card, bound to the widget as the card showed it (`digest`): it is copied under its own chat's
context and stamped with that chat's domain. There is no add here: Dave adds a library widget
to a chat when the owner asks him to (`widget action=library_add`; owner, 2026-12-27), so the
page is for browsing, Remove, and Refresh: a run of the item on its own that keeps its new
picture, so the page never passes off the picture from its save as current.
"""

import uuid
from typing import Any, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from jbrain.agent import widget_shares, widgetresearch
from jbrain.agent.widgetlibrary import (
    MAX_ITEMS,
    LibraryItem,
    NameTaken,
    WidgetLibrary,
    rank,
)
from jbrain.agent.widgets import StaleProposal, WidgetBusy, WidgetRefused, WidgetRepo
from jbrain.agent.widgettools import WidgetRunner
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.db.session import SessionContext

log = structlog.get_logger()

router = APIRouter(prefix="/agent/widget-library", dependencies=[Depends(owner_only)])


def _library(request: Request) -> WidgetLibrary:
    library = getattr(request.app.state, "widget_library", None)
    if library is None:
        raise HTTPException(status_code=503, detail="The widget library isn't on this box.")
    return cast(WidgetLibrary, library)


def _widgets(request: Request) -> WidgetRepo:
    return cast(WidgetRepo, request.app.state.widgets)


def _key(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"no such {what}") from exc


async def _chat(request: Request, owner: SessionContext, session_id: str) -> tuple[Any, str]:
    resolved = await _widgets(request).chat(owner, _key(session_id, "chat"))
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    return resolved


class FileOut(BaseModel):
    name: str
    filename: str
    size: int


class ResearchLabelOut(BaseModel):
    """A copy's research, in the box's words: the hosts it cited, when it was produced, and
    whether the helper that fed it is gone."""

    hosts: list[str]
    at: str
    stopped: bool


def research_label(item: LibraryItem) -> ResearchLabelOut | None:
    if item.research is None:
        return None
    label = widgetresearch.label(item.research_snapshot)
    return ResearchLabelOut(**label) if label is not None else None


class ItemOut(BaseModel):
    """A library item as its row in the list shows it: what it is, what it fetches (by host),
    the files that go with it, its inputs and buttons by count, and how many chats use it."""

    id: str
    name: str
    title: str
    description: str
    topic: str
    domain: str
    hosts: list[str]
    sources: int
    files: list[FileOut]
    inputs: int
    buttons: int
    alert: bool
    has_preview: bool
    # When the picture was drawn; null for one saved before that was kept.
    preview_at: str | None
    used_in: int
    created_at: str
    updated_at: str
    # Whether it carries a helper's research, and that research's label once there is some.
    has_research: bool = False
    research: ResearchLabelOut | None = None

    @classmethod
    def of(cls, item: LibraryItem, used_in: int) -> "ItemOut":
        kinds = [c.get("type") for c in item.controls]
        return cls(
            id=item.id,
            name=item.name,
            title=item.title,
            description=item.description,
            topic=item.topic,
            domain=item.domain_code,
            hosts=item.hosts,
            sources=len(item.sources),
            files=[FileOut(name=f.name, filename=f.filename, size=f.size) for f in item.files],
            inputs=sum(k in ("number", "choice", "toggle", "text") for k in kinds),
            buttons=sum(k in ("button", "ask") for k in kinds),
            alert=item.alert_template is not None,
            has_preview=item.preview_sha256 is not None,
            preview_at=item.preview_at.isoformat() if item.preview_at else None,
            used_in=used_in,
            created_at=item.created_at.isoformat(),
            updated_at=item.updated_at.isoformat(),
            has_research=item.research is not None,
            research=research_label(item),
        )


class ChatRef(BaseModel):
    id: str
    title: str


class DetailOut(ItemOut):
    """A widget's page: its row, the chats that use it, the chat it was saved from (when it is
    still there) and each input by label."""

    chats: list[ChatRef] = Field(default_factory=list)
    saved_from: ChatRef | None = None
    input_labels: list[str] = Field(default_factory=list)


class ListOut(BaseModel):
    items: list[ItemOut]
    topics: list[str]
    max: int


@router.get("")
async def list_library(
    request: Request, principal: PrincipalDep, q: str = "", topic: str = ""
) -> ListOut:
    """The library: newest first, or with `q`, best fit first, ranked as Dave's `library_find`
    ranks it, so the page finds what he would."""
    owner = ctx_for(principal)
    repo = _library(request).repo
    every = await repo.list(owner)
    rows = await repo.list(owner, topic=topic[:40]) if topic else every
    if q.strip():
        rows = [(m.item, m.used_in) for m in rank(rows, q[:120], limit=MAX_ITEMS)]
    topics = sorted({i.topic for i, _ in every if i.topic})
    return ListOut(items=[ItemOut.of(i, n) for i, n in rows], topics=topics, max=MAX_ITEMS)


class SavedOut(BaseModel):
    item: ItemOut | None
    digest: str | None = None


@router.get("/from-widget/{widget_id}")
async def saved_from_widget(request: Request, principal: PrincipalDep, widget_id: str) -> SavedOut:
    """The library copy last saved from this chat widget, for its save card: saved, and of
    the widget as it is now (`digest`) or of an older version."""
    owner = ctx_for(principal)
    key = _key(widget_id, "widget")
    session_id = await _widgets(request).locate(owner, key)
    if session_id is None:
        raise HTTPException(status_code=404, detail="no such widget")
    scoped, _ = await _chat(request, owner, session_id)
    item = await _library(request).repo.from_widget(scoped, key)
    if item is None:
        return SavedOut(item=None)
    return SavedOut(item=ItemOut.of(item, 0), digest=item.source_digest)


class SaveIn(BaseModel):
    widget_id: str
    digest: str = Field(min_length=64, max_length=64)
    title: str = Field(max_length=200)
    description: str = Field(default="", max_length=600)
    topic: str = Field(default="", max_length=60)
    # The item to write over, when the owner picked Replace for a name already in the library.
    replace_id: str | None = None
    # The picture the card showed, packed rather than whatever the widget drew since.
    image_id: str | None = Field(default=None, max_length=64)


class SaveOut(BaseModel):
    """Saved (`item`), or not, because the name is the library's already (`taken`): the card
    then offers Replace or another name."""

    item: ItemOut | None = None
    taken: ChatRef | None = None


@router.post("")
async def save_to_library(request: Request, principal: PrincipalDep, body: SaveIn) -> SaveOut:
    """The save card's Save."""
    library = _library(request)
    try:
        item = await library.save(
            ctx_for(principal),
            _key(body.widget_id, "widget"),
            digest=body.digest,
            title=body.title,
            description=body.description,
            topic=body.topic,
            replace_id=_key(body.replace_id, "library widget") if body.replace_id else None,
            image_id=body.image_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaleProposal as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except NameTaken as exc:
        return SaveOut(taken=ChatRef(id=exc.existing.id, title=exc.existing.title))
    except WidgetRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log.info("widgets.library_saved", files=len(item.files), replaced=body.replace_id is not None)
    return SaveOut(item=ItemOut.of(item, 0))


async def _detail(library: WidgetLibrary, owner: SessionContext, item: LibraryItem) -> DetailOut:
    key = item.id
    chats = await library.repo.chats(owner, key)
    saved_from = None
    if item.source_session_id is not None:
        title = await library.repo.chat_title(owner, item.source_session_id)
        if title is not None:
            saved_from = ChatRef(id=item.source_session_id, title=title)
    row = ItemOut.of(item, len(chats))
    return DetailOut(
        **row.model_dump(),
        chats=[ChatRef(id=i, title=t) for i, t in chats],
        saved_from=saved_from,
        input_labels=[
            str(c.get("label") or c.get("name") or "")
            for c in item.controls
            if c.get("type") in ("number", "choice", "toggle", "text")
        ],
    )


@router.get("/{item_id}")
async def library_item(request: Request, principal: PrincipalDep, item_id: str) -> DetailOut:
    owner = ctx_for(principal)
    library = _library(request)
    item = await library.repo.get(owner, _key(item_id, "library widget"))
    if item is None:
        raise HTTPException(status_code=404, detail="no such library widget")
    return await _detail(library, owner, item)


class RefreshOut(BaseModel):
    """The page after a Refresh: the item with its new picture, or as it was and why not."""

    item: DetailOut
    error: str | None = None


@router.post("/{item_id}/refresh")
async def refresh_library_item(
    request: Request, principal: PrincipalDep, item_id: str
) -> RefreshOut:
    """The page's Refresh: the item run on its own with its inputs' defaults, no LLM turn and
    no chat, its new picture kept as the item's. 409 while a refresh of it runs."""
    runner = cast(WidgetRunner | None, getattr(request.app.state, "widget_runner", None))
    if runner is None:
        raise HTTPException(status_code=503, detail="This box has no Python sandbox to run it.")
    owner = ctx_for(principal)
    library = _library(request)
    try:
        item, error = await library.refresh(owner, _key(item_id, "library widget"), runner)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WidgetBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    log.info("widgets.library_refreshed", ok=error is None)
    return RefreshOut(item=await _detail(library, owner, item), error=error)


@router.get("/{item_id}/preview")
async def library_preview(request: Request, principal: PrincipalDep, item_id: str) -> Response:
    """The item's own copy of its widget's newest picture."""
    data = await _library(request).preview(ctx_for(principal), _key(item_id, "library widget"))
    if data is None:
        raise HTTPException(status_code=404, detail="no picture")
    return Response(
        content=data, media_type="image/png", headers={"Cache-Control": "private, no-cache"}
    )


@router.delete("/{item_id}")
async def remove_from_library(
    request: Request, principal: PrincipalDep, item_id: str
) -> dict[str, bool]:
    """Remove: the chats' copies stay, and stop naming it."""
    removed = await _library(request).repo.remove(
        ctx_for(principal), _key(item_id, "library widget")
    )
    if not removed:
        raise HTTPException(status_code=404, detail="no such library widget")
    return {"removed": True}


# --- share links (a no-login view of one widget's picture) ---------------------------------
# The public read side is `api/widget_share.py`; these are the owner's mint, list and revoke.


class WidgetShareOut(BaseModel):
    id: str
    created_at: str
    last_viewed_at: str | None
    view_count: int


class MintedWidgetShareOut(WidgetShareOut):
    # The bearer secret, shown exactly once; only its hash is kept.
    token: str


def _share_out(link: widget_shares.ShareLink) -> WidgetShareOut:
    return WidgetShareOut(
        id=link.id,
        created_at=link.created_at.isoformat(),
        last_viewed_at=link.last_viewed_at.isoformat() if link.last_viewed_at else None,
        view_count=link.view_count,
    )


@router.get("/{item_id}/shares")
async def list_widget_shares(
    request: Request, principal: PrincipalDep, item_id: str
) -> list[WidgetShareOut]:
    links = await widget_shares.list_shares(
        request.app.state.session_maker, ctx_for(principal), _key(item_id, "library widget")
    )
    return [_share_out(link) for link in links]


@router.post("/{item_id}/shares", status_code=201)
async def mint_widget_share(
    request: Request, principal: PrincipalDep, item_id: str
) -> MintedWidgetShareOut:
    """A link anyone can open to see the item's picture, redrawn when they do. 422 for an
    item saved from a firewalled chat."""
    owner = ctx_for(principal)
    item = await _library(request).repo.get(owner, _key(item_id, "library widget"))
    if item is None:
        raise HTTPException(status_code=404, detail="no such library widget")
    try:
        secret, link = await widget_shares.mint_share(request.app.state.session_maker, owner, item)
    except widget_shares.ShareRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return MintedWidgetShareOut(**_share_out(link).model_dump(), token=secret)


@router.delete("/shares/{share_id}", status_code=204)
async def revoke_widget_share(request: Request, principal: PrincipalDep, share_id: str) -> None:
    if not await widget_shares.revoke_share(
        request.app.state.session_maker, ctx_for(principal), share_id
    ):
        raise HTTPException(status_code=404, detail="unknown share link")
