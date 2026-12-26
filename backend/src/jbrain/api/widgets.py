"""A chat's widgets, for the approval card in that chat (WIDGETS_PLAN.md §4.3, W1).

Owner-only. Every route reads and writes under the chat's own narrowed context, as its turn does,
so a health chat's widget is answered under health's scope and no wider. An answer is bound to the
exact addresses its card showed (`digest`): a later save that changed them makes the old card's
Allow a 409, never an approval of addresses the owner did not see.
"""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent.widgets import StaleProposal, Widget, WidgetRepo
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for

router = APIRouter(prefix="/sessions", dependencies=[Depends(owner_only)])


def _repo(request: Request) -> WidgetRepo:
    return cast(WidgetRepo, request.app.state.widgets)


def _key(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"no such {what}") from exc


async def _scoped(request: Request, principal: Any, session_id: str) -> Any:
    resolved = await _repo(request).chat(ctx_for(principal), _key(session_id, "chat"))
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    return resolved[0]


class SourceOut(BaseModel):
    name: str
    url: str


class WidgetOut(BaseModel):
    """Where a widget stands, for its card: whether it runs, whether an ask waits, and the
    addresses that ask (or, with none open, the widget itself) fetches."""

    id: str
    name: str
    approved: bool
    waiting: bool
    sources: list[SourceOut]
    digest: str

    @classmethod
    def of(cls, w: Widget) -> "WidgetOut":
        shown = w.asked_sources
        return cls(
            id=w.id,
            name=w.name,
            approved=w.approved,
            waiting=w.waiting,
            sources=[SourceOut(name=s.name, url=s.url) for s in shown],
            digest=w.digest,
        )


class Answer(BaseModel):
    # The digest the card was drawn with, so the answer is about those addresses (and the code
    # and pad flag beside them) only.
    digest: str = Field(min_length=64, max_length=64)


class DeclineOut(BaseModel):
    # declined: the new widget is gone. kept: the approved widget keeps its own sources.
    state: Literal["declined", "kept"]


@router.get("/{session_id}/widgets/{widget_id}")
async def get_widget(
    request: Request, principal: PrincipalDep, session_id: str, widget_id: str
) -> WidgetOut:
    scoped = await _scoped(request, principal, session_id)
    widget = await _repo(request).get(scoped, session_id, _key(widget_id, "widget"))
    if widget is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return WidgetOut.of(widget)


@router.post("/{session_id}/widgets/{widget_id}/approve")
async def approve_widget(
    request: Request, principal: PrincipalDep, session_id: str, widget_id: str, body: Answer
) -> WidgetOut:
    """The card's Allow: the addresses it listed become the ones the widget fetches."""
    scoped = await _scoped(request, principal, session_id)
    try:
        done = await _repo(request).approve(
            scoped, session_id, _key(widget_id, "widget"), digest=body.digest, now=datetime.now(UTC)
        )
    except StaleProposal as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no widget waiting for you")
    return WidgetOut.of(done)


@router.post("/{session_id}/widgets/{widget_id}/decline")
async def decline_widget(
    request: Request, principal: PrincipalDep, session_id: str, widget_id: str, body: Answer
) -> DeclineOut:
    """The card's Don't: a new widget is removed; an approved one keeps its own sources."""
    scoped = await _scoped(request, principal, session_id)
    try:
        state = await _repo(request).decline(
            scoped, session_id, _key(widget_id, "widget"), digest=body.digest
        )
    except StaleProposal as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if state is None:
        raise HTTPException(status_code=404, detail="no widget waiting for you")
    return DeclineOut(state=cast(Literal["declined", "kept"], state))
