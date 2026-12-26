"""A chat's widgets, for the approval card and the widget card in that chat (WIDGETS_PLAN.md
§4.3, §5, §5b; W1-W2).

Owner-only. Every route reads and writes under the chat's own narrowed context, as its turn does,
so a health chat's widget is answered under health's scope and no wider. An answer is bound to the
exact addresses its card showed (`digest`): a later save that changed them makes the old card's
Allow a 409, never an approval of addresses the owner did not see.

The widget card's routes (`cards`, under `/agent/widgets/{id}`) are its refresh and its controls:
a run with no LLM turn, one at a time, and the owner's values for the inputs. They are the only
writer of those values, so a turn never sets what fills a URL slot.
"""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent.loop import ToolContext
from jbrain.agent.widgetcontrols import ask_of, fill_message
from jbrain.agent.widgets import (
    StaleProposal,
    Widget,
    WidgetBusy,
    WidgetRefused,
    WidgetRepo,
    is_running,
)
from jbrain.agent.widgettools import WidgetRun, WidgetRunner
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.db.session import SessionContext

router = APIRouter(prefix="/sessions", dependencies=[Depends(owner_only)])
cards = APIRouter(prefix="/agent/widgets", dependencies=[Depends(owner_only)])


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
    controls: list[dict[str, Any]] = Field(default_factory=list)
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
            controls=list(w.asked_controls),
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


# --- the widget card: refresh and controls ---------------------------------------------------


class CardOut(BaseModel):
    """The widget card's newest state: the picture, the times its chip shows, the last run's
    error, the approved controls with the owner's values, and the ask button's message filled
    with them (shown word for word before it posts)."""

    id: str
    session_id: str
    name: str
    approved: bool
    running: bool
    image_id: str | None
    as_of: str | None
    fetched_at: str | None
    ran_at: str | None
    ok_at: str | None
    error: str | None
    controls: list[dict[str, Any]]
    values: dict[str, Any]
    ask: str | None

    @classmethod
    def of(
        cls, w: Widget, ran: WidgetRun | None = None, ran_at: datetime | None = None
    ) -> "CardOut":
        last = w.last_result or {}
        result = ran.result if ran is not None else None
        ask = ask_of(w.controls)
        values = w.values
        stamp = ran_at or w.last_run_at
        ok = ran_at if ran is not None and ran.error is None else w.last_ok_at
        return cls(
            id=w.id,
            session_id=w.session_id,
            name=w.name,
            approved=w.approved,
            running=is_running(w.id),
            image_id=(ran.image_id if ran is not None else None) or w.last_image_id,
            as_of=result.as_of if result is not None else last.get("as_of"),
            fetched_at=(ran.fetched_at if ran is not None else None) or last.get("fetched_at"),
            ran_at=stamp.isoformat() if stamp else None,
            ok_at=ok.isoformat() if ok else None,
            error=ran.error if ran is not None else w.last_error,
            controls=list(w.controls),
            values=values,
            ask=fill_message(ask["message"], values) if ask is not None else None,
        )


class RunIn(BaseModel):
    # The button pressed, or none for the picture's refresh chip.
    action: str | None = Field(default=None, max_length=24)


class ValuesIn(BaseModel):
    values: dict[str, Any] = Field(max_length=6)


async def _card(request: Request, principal: Any, widget_id: str) -> tuple[SessionContext, Widget]:
    """The widget and its chat's narrowed context. Found under the owner's context, then read
    again under the chat's, so a route never reaches past the scopes its chat runs with."""
    key = _key(widget_id, "widget")
    repo = _repo(request)
    session_id = await repo.locate(ctx_for(principal), key)
    if session_id is None:
        raise HTTPException(status_code=404, detail="no such widget")
    scoped = await _scoped(request, principal, session_id)
    widget = await repo.get(scoped, session_id, key)
    if widget is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return scoped, widget


@cards.get("/{widget_id}")
async def widget_card(request: Request, principal: PrincipalDep, widget_id: str) -> CardOut:
    _, widget = await _card(request, principal, widget_id)
    return CardOut.of(widget)


@cards.post("/{widget_id}/run")
async def run_widget(
    request: Request, principal: PrincipalDep, widget_id: str, body: RunIn | None = None
) -> CardOut:
    """The card's refresh chip or one of its buttons: one run with the owner's values and no
    LLM turn. 409 while the widget runs (Dave's run or another tap) or waits for its OK."""
    runner = cast(WidgetRunner | None, getattr(request.app.state, "widget_runner", None))
    if runner is None:
        raise HTTPException(status_code=503, detail="This box has no Python sandbox to run it.")
    scoped, widget = await _card(request, principal, widget_id)
    # The run's own context: the chat's narrowed scope, and the pad as the chat's root turn
    # holds it, since a pad widget reads and writes the same pad its turns do.
    ctx = ToolContext(
        session=scoped,
        scopes=tuple(scoped.domain_scopes),
        agent_session_id=widget.session_id,
        agent_tools=frozenset({"pad_read"}),
    )
    action = body.action if body is not None else None
    ran_at = datetime.now(UTC)
    try:
        ran = await runner.run(ctx, scoped, widget, action=action)
    except WidgetBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WidgetRefused as exc:
        status = 422 if action is not None and widget.approved else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    fresh = await _repo(request).get(scoped, widget.session_id, widget.id)
    return CardOut.of(fresh or widget, ran, ran_at)


@cards.put("/{widget_id}/controls")
async def set_controls(
    request: Request, principal: PrincipalDep, widget_id: str, body: ValuesIn
) -> CardOut:
    """The owner's values for the card's inputs, each checked against its declared type,
    range or list. The only way any value is ever set."""
    scoped, widget = await _card(request, principal, widget_id)
    try:
        done = await _repo(request).set_values(
            scoped, widget.session_id, widget.id, body.values, now=datetime.now(UTC)
        )
    except WidgetRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return CardOut.of(done)
