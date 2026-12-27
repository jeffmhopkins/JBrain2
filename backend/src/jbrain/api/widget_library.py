"""The box-wide widget library's routes (WIDGETS_PLAN.md, "Widget library").

Owner-only. The library page reads under the owner's whole context; a chat's sheet passes its
chat and reads under that chat's narrowed one, so it lists only what that chat may hold. A save
is the owner's tap on Dave's save card, bound to the widget as the card showed it (`digest`):
it is copied under its own chat's context and stamped with that chat's domain. An add reads the
item under the target chat's context, so a firewalled chat's widget can't be put in a chat that
doesn't see its domain; the owner's tap is the approval, the copy runs once, and its card is
posted in the chat as a box card no replay hands Dave, who hears of it at his next turn instead.
"""

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.widgetlibrary import (
    MAX_ITEMS,
    LibraryItem,
    NameTaken,
    WidgetLibrary,
)
from jbrain.agent.widgets import StaleProposal, WidgetRefused, WidgetRepo
from jbrain.agent.widgettools import WidgetRun, WidgetRunner, card_view
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.api.widgets import _run_ctx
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
    used_in: int
    created_at: str
    updated_at: str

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
            used_in=used_in,
            created_at=item.created_at.isoformat(),
            updated_at=item.updated_at.isoformat(),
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
    request: Request,
    principal: PrincipalDep,
    session_id: str | None = None,
    q: str = "",
    topic: str = "",
) -> ListOut:
    """The library, newest first. With `session_id`, only what that chat may hold."""
    owner = ctx_for(principal)
    ctx = (await _chat(request, owner, session_id))[0] if session_id else owner
    library = _library(request)
    rows = await library.repo.list(ctx, query=q[:120], topic=topic[:40])
    every = rows if not q and not topic else await library.repo.list(ctx)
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


@router.get("/{item_id}")
async def library_item(request: Request, principal: PrincipalDep, item_id: str) -> DetailOut:
    owner = ctx_for(principal)
    library = _library(request)
    key = _key(item_id, "library widget")
    item = await library.repo.get(owner, key)
    if item is None:
        raise HTTPException(status_code=404, detail="no such library widget")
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


@router.get("/{item_id}/preview")
async def library_preview(request: Request, principal: PrincipalDep, item_id: str) -> Response:
    """The item's own copy of its widget's newest picture."""
    data = await _library(request).preview(ctx_for(principal), _key(item_id, "library widget"))
    if data is None:
        raise HTTPException(status_code=404, detail="no picture")
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "private"})


class AddIn(BaseModel):
    session_id: str


class AddOut(BaseModel):
    widget_id: str
    session_id: str
    name: str
    title: str
    # The run that drew its card right after it was added, and what went wrong if it failed.
    ran: bool
    error: str | None = None


@router.post("/{item_id}/add")
async def add_to_chat(
    request: Request, principal: PrincipalDep, item_id: str, body: AddIn
) -> AddOut:
    """Add in the library, on a widget's page or in a chat's sheet: a copy in the chat, allowed
    by this tap, run once so its card is current, and posted in the chat."""
    owner = ctx_for(principal)
    library = _library(request)
    key = _key(item_id, "library widget")
    session_id = _key(body.session_id, "chat")
    info = await cast(AgentSessionRepo, request.app.state.agent_sessions).get(owner, session_id)
    if info is None:
        raise HTTPException(status_code=404, detail="no such chat")
    if info.agent != "jerv":
        raise HTTPException(status_code=422, detail="Only a Dave chat holds widgets.")
    scoped, domain = await _chat(request, owner, session_id)
    item = await library.repo.get(scoped, key)
    if item is None:
        seen = await library.repo.get(owner, key)
        if seen is None:
            raise HTTPException(status_code=404, detail="no such library widget")
        # The firewall, said plainly: the owner sees every domain, the chat only its own.
        raise HTTPException(
            status_code=409,
            detail=f"It was saved from a {seen.domain_code} chat, so it goes only in a chat"
            f" that sees {seen.domain_code}.",
        )
    now = datetime.now(UTC)
    try:
        added = await library.add(owner, item, session_id, scoped, domain, approved_by="owner_card")
    except WidgetRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    widget = added.widget
    ran = WidgetRun()
    runner = cast(WidgetRunner | None, getattr(request.app.state, "widget_runner", None))
    if runner is not None:
        try:
            ran = await runner.run(_run_ctx(scoped, widget), scoped, widget)
        except WidgetRefused as exc:
            ran = WidgetRun(error=str(exc))
    fresh = await _widgets(request).get(scoped, session_id, widget.id) or widget
    await _post_card(request, owner, fresh, ran, item, now)
    log.info("widgets.library_added", files=len(added.files), ran=ran.error is None)
    return AddOut(
        widget_id=fresh.id,
        session_id=session_id,
        name=fresh.name,
        title=fresh.shown_title,
        ran=runner is not None and ran.error is None,
        error=ran.error,
    )


async def _post_card(
    request: Request,
    owner: SessionContext,
    widget: Any,
    ran: WidgetRun,
    item: LibraryItem,
    now: datetime,
) -> None:
    """The new widget's card in the chat, under a divider naming where it came from. Best
    effort: the widget is added whatever happens here, and the Tasks tab lists it."""
    transcript = getattr(request.app.state, "agent_transcript", None)
    if transcript is None:
        return
    view = card_view(widget, ran, now)
    step: dict[str, Any] = {
        "id": f"shown_{uuid.uuid4().hex[:12]}",
        "name": "widget",
        "ok": True,
        "sources": [],
        "text_offset": 0,
        "reasoning_offset": 0,
        "summary": f"Added {item.title} from the widget library.",
        "args": {"action": "library_add"},
        **({"view": view.model_dump()} if view is not None else {}),
    }
    try:
        await transcript.record_shown(
            owner,
            session_id=widget.session_id,
            steps=[step],
            continuation={
                "widget_added": item.title,
                "widget_id": widget.id,
                "at": now.isoformat(),
            },
        )
    except Exception:  # noqa: BLE001 — the card is a courtesy; the add stands without it
        log.warning("widgets.library_card_failed", exc_info=True)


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
