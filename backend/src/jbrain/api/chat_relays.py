"""Messages between the owner's chats, for the app: the card's answer, its state, Take back and
Stop (docs/archive/CROSS_CHAT_MESSAGES_PLAN.md).

Owner-only. An answer is written here and nowhere else. It starts nothing itself: a sent message
is delivered by the relay runner as soon as the other chat is free.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent.chat_relays import (
    MAX_ITEMS,
    MAX_WORDS,
    Answer,
    ChatRelays,
    Item,
    ItemKind,
    Refused,
    Relay,
    ReplyState,
    State,
)
from jbrain.agent.relay_questions import MAX_ANSWER, Question, QuestionState, RelayQuestions
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for

router = APIRouter(prefix="/chat-relays", dependencies=[Depends(owner_only)])


class ChatRef(BaseModel):
    id: str
    title: str


class StepOut(BaseModel):
    name: str
    ok: bool


class ItemOut(BaseModel):
    id: str
    key: str
    title: str
    kind: ItemKind
    direction: Literal["out", "back"]
    mode: Literal["read", "edit"]
    why: str
    unlinked: bool


class LinkedOut(BaseModel):
    """A thing another chat lent this one, for its shelf's ↙ tiles."""

    item: ItemOut
    maker: ChatRef
    # False once the two chats stop passing the rule: shown as "no longer available".
    live: bool


class QuestionOut(BaseModel):
    """A question the asked chat put to the owner about the message (X4)."""

    id: str
    question: str
    options: list[str]
    state: QuestionState
    answer: str | None
    # He chose to let it go on without his answer.
    passed: bool
    created_at: datetime | None = None


class QuestionAnswerIn(BaseModel):
    # None passes: the chat goes on without his answer.
    answer: str | None = Field(default=None, min_length=1, max_length=MAX_ANSWER)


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
    # The things it links, going out with it and coming back with its reply.
    items: list[ItemOut] = []
    # What the asked chat asked the owner about it, oldest first.
    questions: list[QuestionOut] = []


class AnswerIn(BaseModel):
    answer: Literal["once", "chat", "no"]
    # The owner's edit of the words on the card, if he made one.
    words: str | None = Field(default=None, max_length=MAX_WORDS)
    # The things he took off the card: they don't go.
    drop: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    # His Read only / Can edit toggles, by key.
    modes: dict[str, Literal["read", "edit"]] = Field(default_factory=dict, max_length=MAX_ITEMS)


class StopIn(BaseModel):
    from_session_id: str
    to_session_id: str


def _relays(request: Request) -> ChatRelays:
    return ChatRelays(request.app.state.session_maker)


def _item_out(i: Item) -> ItemOut:
    return ItemOut(
        id=i.id,
        key=i.key,
        title=i.title,
        kind=i.kind,
        direction=i.direction,
        mode=i.mode,
        why=i.why,
        unlinked=i.unlinked,
    )


def _question_out(q: Question) -> QuestionOut:
    return QuestionOut(
        id=q.id,
        question=q.question,
        options=list(q.options),
        state=q.state,
        answer=q.answer,
        passed=q.passed,
        created_at=q.created_at,
    )


def _out(
    relay: Relay,
    steps: list[tuple[str, bool]] | None = None,
    items: list[Item] | None = None,
    questions: list[Question] | None = None,
) -> RelayOut:
    return RelayOut(
        questions=[_question_out(q) for q in questions or []],
        items=[_item_out(i) for i in items or []],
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


@router.get("/linked")
async def linked_into(request: Request, principal: PrincipalDep, chat: str) -> list[LinkedOut]:
    """What other chats lent this one, newest first, for its shelf."""
    rows = await _relays(request).linked_into(ctx_for(principal), chat)
    return [
        LinkedOut(
            item=_item_out(r.item),
            maker=ChatRef(id=r.maker_id, title=r.maker_title),
            live=r.live,
        )
        for r in rows
    ]


@router.post("/items/{item_id}/unlink", status_code=204)
async def unlink_item(request: Request, principal: PrincipalDep, item_id: str) -> None:
    """End a link for good: the other chat can't open that thing again. 404 when unknown."""
    if not await _relays(request).unlink(ctx_for(principal), item_id):
        raise HTTPException(status_code=404, detail="no such link")


@router.get("/{relay_id}")
async def get_relay(request: Request, principal: PrincipalDep, relay_id: str) -> RelayOut:
    """Where a message stands, for a card drawn after a reload or on another device."""
    relays = _relays(request)
    ctx = ctx_for(principal)
    relay = await relays.get(ctx, relay_id)
    if relay is None:
        raise HTTPException(status_code=404, detail="no such message")
    asked = await RelayQuestions(request.app.state.session_maker).for_relay(ctx, relay_id)
    return _out(relay, await relays.steps(ctx, relay), await relays.items(ctx, relay_id), asked)


@router.post("/{relay_id}/questions/{question_id}/answer")
async def answer_question(
    request: Request,
    principal: PrincipalDep,
    relay_id: str,
    question_id: str,
    body: QuestionAnswerIn,
) -> QuestionOut:
    """The owner's answer to the asked chat's question, or his pass (no `answer`): it starts
    that chat's next turn on the message. 409 once answered differently, or when the message is
    no longer being read or the two chats may no longer message each other."""
    try:
        got = await RelayQuestions(request.app.state.session_maker).answer(
            ctx_for(principal), relay_id, question_id, body.answer
        )
    except Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if got is None:
        raise HTTPException(status_code=404, detail="no such question")
    return _question_out(got)


@router.post("/{relay_id}/answer")
async def answer_relay(
    request: Request, principal: PrincipalDep, relay_id: str, body: AnswerIn
) -> RelayOut:
    """The owner's tap on the card. 409 when it was replaced or answered differently, or the two
    chats may no longer message each other."""
    try:
        relays = _relays(request)
        ctx = ctx_for(principal)
        relay = await relays.answer(ctx, relay_id, body.answer, body.words, body.drop, body.modes)
    except Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if relay is None:
        raise HTTPException(status_code=404, detail="no such message")
    return _out(relay, items=await relays.items(ctx, relay_id))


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
