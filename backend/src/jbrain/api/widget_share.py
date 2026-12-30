"""The PUBLIC widget-share surface: unauthenticated by design (the token is the credential), the
read side of the owner mint/list/revoke in `widget_library.py`.

Every route resolves `{token}` to a live link first and answers 404 on an unknown or revoked
one. A visitor reads the one library item the link pins (`widget_library_share`, 0429): its
title, description, when its picture was drawn, and the picture. `redraw` reruns it as the
library page's Refresh does, at most once every two minutes per item and never with the
visitor's inputs (it takes no body), and answers with the item as it then stands, never the
run's error. Responses are rate-limited, `no-referrer`, `noindex` and `no-store`. This router
carries NO owner dependency — do not add owner reads here.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 - Pydantic needs the runtime symbol
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from jbrain.agent import widget_shares
from jbrain.api.client_ip import client_ip
from jbrain.api.widget_library import ResearchLabelOut, research_label
from jbrain.locations.ratelimit import TokenBucket

if TYPE_CHECKING:
    from jbrain.agent.widgetlibrary import LibraryItem, WidgetLibrary
    from jbrain.agent.widgettools import WidgetRunner

router = APIRouter(prefix="/widget-share/{token}")

_HARDEN = {
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    # Every open is the picture as it stands; a cached copy would show an old one.
    "Cache-Control": "no-store",
}
_GONE = "unknown or revoked share link"


def get_limiter(request: Request) -> TokenBucket:
    return cast(TokenBucket, request.app.state.widget_share_rate_limiter)


def get_redraw_limiter(request: Request) -> TokenBucket:
    return cast(TokenBucket, request.app.state.widget_share_redraw_rate_limiter)


LimiterDep = Annotated[TokenBucket, Depends(get_limiter)]
RedrawLimiterDep = Annotated[TokenBucket, Depends(get_redraw_limiter)]


class SharedWidgetOut(BaseModel):
    """What a visitor sees: the widget's name, its one line, and its picture's time."""

    title: str
    description: str
    has_picture: bool
    drawn_at: datetime | None
    width: int
    # The research its picture may draw, labeled by the box from the snapshot.
    research: ResearchLabelOut | None = None


def _allow(request: Request, bucket: TokenBucket) -> None:
    if not bucket.allow(client_ip(request) or "unknown"):
        raise HTTPException(status_code=429, detail="rate limited")


def _library(request: Request) -> WidgetLibrary:
    library = getattr(request.app.state, "widget_library", None)
    if library is None:
        raise HTTPException(status_code=404, detail=_GONE)
    return cast("WidgetLibrary", library)


async def _link(
    request: Request, token: str, *, count_view: bool = False
) -> widget_shares.ShareLink:
    link = await widget_shares.resolve_share(
        request.app.state.session_maker, token, count_view=count_view
    )
    if link is None:
        raise HTTPException(status_code=404, detail=_GONE)
    return link


def _out(item: LibraryItem | None, response: Response) -> SharedWidgetOut:
    if item is None:
        raise HTTPException(status_code=404, detail=_GONE)
    response.headers.update(_HARDEN)
    return SharedWidgetOut(
        title=item.title,
        description=item.description,
        has_picture=item.preview_sha256 is not None,
        drawn_at=item.preview_at,
        width=item.width,
        research=research_label(item),
    )


@router.get("")
async def view_widget_share(
    token: str, request: Request, response: Response, limiter: LimiterDep
) -> SharedWidgetOut:
    _allow(request, limiter)
    library = _library(request)
    link = await _link(request, token, count_view=True)
    return _out(await widget_shares.shared_item(library, link), response)


@router.get("/picture")
async def widget_share_picture(token: str, request: Request, limiter: LimiterDep) -> Response:
    _allow(request, limiter)
    library = _library(request)
    link = await _link(request, token)
    data = await widget_shares.shared_picture(library, link)
    if data is None:
        raise HTTPException(status_code=404, detail="no picture")
    return Response(content=data, media_type="image/png", headers=_HARDEN)


@router.post("/redraw")
async def redraw_widget_share(
    token: str, request: Request, response: Response, limiter: RedrawLimiterDep
) -> SharedWidgetOut:
    """Redraw the picture if it is over two minutes old. A box with no sandbox, a run already
    going or a failed run answer with the picture as it was."""
    _allow(request, limiter)
    library = _library(request)
    link = await _link(request, token)
    runner = cast("WidgetRunner | None", getattr(request.app.state, "widget_runner", None))
    if runner is None:
        return _out(await widget_shares.shared_item(library, link), response)
    return _out(await widget_shares.redraw(library, runner, link), response)
