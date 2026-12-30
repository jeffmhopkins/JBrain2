"""The Android app's home-screen widgets (WIDGETS_PLAN.md W5): the widget library as the phone's
widget picker lists it, and an item's picture, drawn fresh or as last kept.

The phone's own, as `/app/logs` is: it answers only on the owner site, to a request whose client
certificate `OwnerDeviceGuard` matched to an enrolled, confirmed phone, with no session, since a
home-screen widget redraws with the app closed. Each call works as the owner, who the phone stands
for in the app anyway (its key signs the WebView in), so it sees what the library page sees. Every
route is a JSON POST from the app itself (`from_the_tracker`): the key also rides the WebView's
requests, and no page may pass for the app.
"""

import base64
import uuid
from typing import cast

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from jbrain.agent.widgetlibrary import LibraryItem, WidgetLibrary
from jbrain.agent.widgets import WidgetBusy
from jbrain.agent.widgettools import WidgetRunner
from jbrain.api.location_app import PhoneDep, from_the_tracker
from jbrain.db.session import SessionContext

log = structlog.get_logger()

router = APIRouter(prefix="/app/widgets")


def _library(request: Request) -> WidgetLibrary:
    library = getattr(request.app.state, "widget_library", None)
    if library is None:
        raise HTTPException(status_code=503, detail="The widget library isn't on this box.")
    return cast(WidgetLibrary, library)


def _owner(owner_id: str) -> SessionContext:
    return SessionContext(principal_id=owner_id, principal_kind="owner")


def _key(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="no such library widget") from exc


class ItemOut(BaseModel):
    id: str
    title: str
    topic: str
    has_preview: bool


class ListOut(BaseModel):
    items: list[ItemOut]


class PictureOut(BaseModel):
    """What the home-screen widget draws: the picture (base64 PNG, null when the item has none),
    when it was drawn, and why a refresh drew nothing new."""

    id: str
    title: str
    preview_at: str | None
    png: str | None
    error: str | None = None


async def _picture(
    library: WidgetLibrary, owner: SessionContext, item: LibraryItem, error: str | None = None
) -> PictureOut:
    data = await library.preview(owner, item.id)
    return PictureOut(
        id=item.id,
        title=item.title,
        preview_at=item.preview_at.isoformat() if item.preview_at else None,
        png=base64.b64encode(data).decode("ascii") if data is not None else None,
        error=error,
    )


@router.post("/list")
async def phone_widget_list(request: Request, phone: PhoneDep) -> ListOut:
    """The library, newest first, for the phone's widget picker."""
    from_the_tracker(request)
    _, owner_id = phone
    rows = await _library(request).repo.list(_owner(owner_id))
    return ListOut(
        items=[
            ItemOut(id=i.id, title=i.title, topic=i.topic, has_preview=i.preview_sha256 is not None)
            for i, _ in rows
        ]
    )


@router.post("/{item_id}/picture")
async def phone_widget_picture(request: Request, phone: PhoneDep, item_id: str) -> PictureOut:
    """The item's picture as last drawn, without running it."""
    from_the_tracker(request)
    _, owner_id = phone
    owner = _owner(owner_id)
    library = _library(request)
    item = await library.repo.get(owner, _key(item_id))
    if item is None:
        raise HTTPException(status_code=404, detail="no such library widget")
    return await _picture(library, owner, item)


@router.post("/{item_id}/refresh")
async def phone_widget_refresh(request: Request, phone: PhoneDep, item_id: str) -> PictureOut:
    """The item run on its own, as the library page's Refresh runs it (no LLM turn, no chat),
    and its new picture. A failed run answers the last good picture and why; one already
    running answers the picture it has, since the phone only wants something current to draw."""
    from_the_tracker(request)
    device, owner_id = phone
    owner = _owner(owner_id)
    library = _library(request)
    key = _key(item_id)
    runner = cast(WidgetRunner | None, getattr(request.app.state, "widget_runner", None))
    error: str | None
    if runner is None:
        item = await library.repo.get(owner, key)
        error = "This box has no Python sandbox to run it."
    else:
        try:
            item, error = await library.refresh(owner, key, runner)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except WidgetBusy:
            item, error = await library.repo.get(owner, key), None
    if item is None:
        raise HTTPException(status_code=404, detail="no such library widget")
    log.info("app.widget_refreshed", device=device.id, ok=error is None)
    return await _picture(library, owner, item, error)
