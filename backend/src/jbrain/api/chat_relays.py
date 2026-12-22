"""Messages between the owner's chats, for the app: the card's answer, its state, Take back and
Stop (docs/plans/CROSS_CHAT_MESSAGES_PLAN.md).

Owner-only. An answer is written here and nowhere else. It starts nothing itself: a sent message
is delivered by the relay runner as soon as the other chat is free.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent.chat_relays import (
    MAX_WORDS,
    Answer,
    ChatRelays,
    Refused,
    Relay,
    ReplyState,
    State,
)
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for

router = APIRouter(prefix="/chat-relays", dependencies=[Depends(owner_only)])


class ChatRef(BaseModel):
    id: str
    title: str


class StepOut(BaseModel):
    name: str
    ok: bool


class RelayOut(BaseModel):
    id: str
    from_chat: ChatRef
    to: ChatRef
    words: str
    answer: Answer | None
    sent_by: Literal["card", "grant"] | None
    state: State
    # What the other chat answered, once its turn ended, and where its way back stands.
    reply: str | None = None
    reply_state: ReplyState | None = None
    # The other chat's tool steps on it so far, for the card that follows it there.
    steps: list[StepOut] = []
    asked_at: datetime | None = None


class AnswerIn(BaseModel):
    answer: Literal["once", "chat", "no"]
    # The owner's edit of the words on the card, if he made one.
    words: str | None = Field(default=None, max_length=MAX_WORDS)


class StopIn(BaseModel):
    from_session_id: str
    to_session_id: str


def _relays(request: Request) -> ChatRelays:
    return ChatRelays(request.app.state.session_maker)


def _out(relay: Relay, steps: list[tuple[str, bool]] | None = None) -> RelayOut:
    return RelayOut(
        # A reply the rule refused on its way back stays off the card too.
        reply=relay.reply_text if relay.reply_state != "failed" else None,
        reply_state=relay.reply_state,
        steps=[StepOut(name=n, ok=ok) for n, ok in steps or []],
        id=relay.id,
        from_chat=ChatRef(id=relay.from_session_id, title=relay.from_title),
        to=ChatRef(id=relay.to_session_id, title=relay.to_title),
        words=relay.words,
        answer=relay.answer,
        sent_by=relay.sent_by,
        state=relay.state,
        asked_at=relay.asked_at,
    )


@router.get("")
async def list_for_chat(request: Request, principal: PrincipalDep, chat: str) -> list[RelayOut]:
    """Every message a chat sent or was sent, newest first: the panel's Other chats group."""
    return [_out(r) for r in await _relays(request).for_chat(ctx_for(principal), chat)]


@router.get("/{relay_id}")
async def get_relay(request: Request, principal: PrincipalDep, relay_id: str) -> RelayOut:
    """Where a message stands, for a card drawn after a reload or on another device."""
    relays = _relays(request)
    ctx = ctx_for(principal)
    relay = await relays.get(ctx, relay_id)
    if relay is None:
        raise HTTPException(status_code=404, detail="no such message")
    return _out(relay, await relays.steps(ctx, relay))


@router.post("/{relay_id}/answer")
async def answer_relay(
    request: Request, principal: PrincipalDep, relay_id: str, body: AnswerIn
) -> RelayOut:
    """The owner's tap on the card. 409 when it was replaced or answered differently, or the two
    chats may no longer message each other."""
    try:
        relay = await _relays(request).answer(ctx_for(principal), relay_id, body.answer, body.words)
    except Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if relay is None:
        raise HTTPException(status_code=404, detail="no such message")
    return _out(relay)


@router.post("/{relay_id}/take-back")
async def take_back(request: Request, principal: PrincipalDep, relay_id: str) -> RelayOut:
    """Take a sent message back before the other chat reads it. 409 once it has."""
    try:
        relay = await _relays(request).take_back(ctx_for(principal), relay_id)
    except Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if relay is None:
        raise HTTPException(status_code=404, detail="no such message")
    return _out(relay)


@router.post("/grants/stop", status_code=204)
async def stop_grant(request: Request, principal: PrincipalDep, body: StopIn) -> None:
    """Stop: end Allow for rest of chat for one pair. Nothing to end is a success."""
    await _relays(request).stop(ctx_for(principal), body.from_session_id, body.to_session_id)
