"""Messages between the owner's chats, for the app: the card's answer, its state, Take back and
Stop (docs/plans/CROSS_CHAT_MESSAGES_PLAN.md).

Owner-only. An answer is written here and nowhere else. It starts nothing itself: a sent message
is delivered by the relay runner as soon as the other chat is free.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent.chat_relays import MAX_WORDS, Answer, ChatRelays, Refused, Relay, State
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for

router = APIRouter(prefix="/chat-relays", dependencies=[Depends(owner_only)])


class ChatRef(BaseModel):
    id: str
    title: str


class RelayOut(BaseModel):
    id: str
    from_chat: ChatRef
    to: ChatRef
    words: str
    answer: Answer | None
    sent_by: Literal["card", "grant"] | None
    state: State


class AnswerIn(BaseModel):
    answer: Literal["once", "chat", "no"]
    # The owner's edit of the words on the card, if he made one.
    words: str | None = Field(default=None, max_length=MAX_WORDS)


class StopIn(BaseModel):
    from_session_id: str
    to_session_id: str


def _relays(request: Request) -> ChatRelays:
    return ChatRelays(request.app.state.session_maker)


def _out(relay: Relay) -> RelayOut:
    return RelayOut(
        id=relay.id,
        from_chat=ChatRef(id=relay.from_session_id, title=relay.from_title),
        to=ChatRef(id=relay.to_session_id, title=relay.to_title),
        words=relay.words,
        answer=relay.answer,
        sent_by=relay.sent_by,
        state=relay.state,
    )


@router.get("/{relay_id}")
async def get_relay(request: Request, principal: PrincipalDep, relay_id: str) -> RelayOut:
    """Where a message stands, for a card drawn after a reload or on another device."""
    relay = await _relays(request).get(ctx_for(principal), relay_id)
    if relay is None:
        raise HTTPException(status_code=404, detail="no such message")
    return _out(relay)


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
