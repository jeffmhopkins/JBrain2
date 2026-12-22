"""Past-chat search for the app: the pop-up's answer, its state, Stop, and what each chat turn may
do (docs/archive/CHAT_SEARCH_PLAN.md).

Owner-only. An answer is written here and nowhere else; the app then starts the reply it allows by
sending the ask's id to `/chat`, which claims it.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Collection
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from jbrain.agent.chat_search_asks import Answer, Ask, ChatSearchAsks, Refused, State
from jbrain.agent.chat_search_pass import MAX_CALLS_ONCE, ChatSearchPass, mentions_past_chats
from jbrain.agent.continuation import TURN_STARTING_TTL_S
from jbrain.agent.session import OWNER_ORIGINS, AgentSessionInfo, AgentSessionRepo
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.db.session import SessionContext

log = structlog.get_logger()

router = APIRouter(prefix="/chat-search", dependencies=[Depends(owner_only)])
sessions_router = APIRouter(prefix="/sessions", dependencies=[Depends(owner_only)])


class AskOut(BaseModel):
    id: str
    session_id: str
    words: str
    answer: Answer | None
    state: State


class AnswerAskIn(BaseModel):
    answer: Literal["once", "chat", "no"]


def _asks(request: Request) -> ChatSearchAsks:
    return ChatSearchAsks(request.app.state.session_maker)


def _out(request: Request, ask: Ask) -> AskOut:
    state = request.app.state
    # A claimed reply is running from the claim, before its turn is listed. One whose setup failed
    # leaves its mark behind, which ages out as a turn's does.
    began = state.chat_search_starting.get(ask.claimed_run_id)
    running = ask.claimed_run_id in state.live_turns or (
        began is not None and time.monotonic() - began < TURN_STARTING_TTL_S
    )
    return AskOut(
        id=ask.id,
        session_id=ask.session_id,
        words=ask.words,
        answer=ask.answer,
        state=ask.state(running=running),
    )


@router.get("/asks/{ask_id}")
async def get_ask(request: Request, principal: PrincipalDep, ask_id: str) -> AskOut:
    """Where an ask stands, for a card drawn after a reload or on another device."""
    ask = await _asks(request).get(ctx_for(principal), ask_id)
    if ask is None:
        raise HTTPException(status_code=404, detail="no such question")
    return _out(request, ask)


@router.post("/asks/{ask_id}/answer")
async def answer_ask(
    request: Request, principal: PrincipalDep, ask_id: str, body: AnswerAskIn
) -> AskOut:
    """The owner's tap on the pop-up. It starts nothing: the app sends the ask to `/chat` next.
    409 when the ask was replaced, ended or answered differently, or the chat has a public link."""
    try:
        ask = await _asks(request).answer(ctx_for(principal), ask_id, body.answer)
    except Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if ask is None:
        raise HTTPException(status_code=404, detail="no such question")
    return _out(request, ask)


@sessions_router.put("/{session_id}/chat-search-grant", status_code=204)
async def always_allow_past_chats(
    request: Request, principal: PrincipalDep, session_id: str
) -> None:
    """Always allow: this chat's Allow for rest of conversation, given from its Settings rather
    than on the card. 404 for a chat that could never ask, 409 under a public link."""
    try:
        sid = str(uuid.UUID(session_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="no such session") from None
    ctx = ctx_for(principal)
    repo: AgentSessionRepo = request.app.state.agent_sessions
    session = await repo.get(ctx, sid)
    if session is None or not could_ask(session):
        raise HTTPException(status_code=404, detail="no such session")
    try:
        granted = await _asks(request).allow(ctx, sid)
    except Refused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if granted is None:
        raise HTTPException(status_code=404, detail="no such session")


@sessions_router.delete("/{session_id}/chat-search-grant", status_code=204)
async def stop_past_chats(request: Request, principal: PrincipalDep, session_id: str) -> None:
    """Stop: end this chat's Allow for rest of conversation. A search running now finds nothing
    more. Nothing to end is a success."""
    try:
        sid = str(uuid.UUID(session_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="no such session") from None
    await _asks(request).stop(ctx_for(principal), sid)


# --- what a /chat turn may do -----------------------------------------------------------


def could_ask(session: AgentSessionInfo) -> bool:
    """A jerv chat the owner or his scheduled task started: one where asking is
    ever possible, whatever he set."""
    return (
        session.agent == "jerv"
        and session.depth == 0
        and session.parent_session_id is None
        and session.origin in OWNER_ORIGINS
    )


def may_ask(session: AgentSessionInfo) -> bool:
    """`could_ask`, unless the owner said Never for this chat. The database holds the same rule
    (`chat_search_ask_check`, migration 0347)."""
    return could_ask(session) and not session.past_chats_never


async def owner_pass(
    request: Request, ctx: SessionContext, session: AgentSessionInfo, *, said: str, spoken: bool
) -> ChatSearchPass | None:
    """The pass of a turn the owner sent: search, under a live Allow for rest of conversation;
    else ask, which only puts up the card his Allow is given on. Whether he wants an old chat is
    jerv's to judge: a list of phrasings missed most of his (2026-12-22). After a Don't allow, his
    own words (`said`) have to name past chats before the card comes back. A turn spoken at the
    desk panel always asks, since the panel can't tell who is talking."""
    if not spoken:
        try:
            granted = await _asks(request).grant(ctx, session.id)
        except Exception:  # noqa: BLE001 - unread is no grant
            log.warning("chat_search.grant_unread", session_id=session.id, exc_info=True)
            granted = None
        if granted is not None:
            return ChatSearchPass("conversation", ask_id=granted)
    if mentions_past_chats([said]):
        return ChatSearchPass("asked")
    try:
        declined = await _asks(request).declined(ctx, session.id)
    except Exception:  # noqa: BLE001 - unread is taken as a no, which he can still talk past
        log.warning("chat_search.answer_unread", session_id=session.id, exc_info=True)
        declined = True
    return None if declined else ChatSearchPass("asked")


async def claim(
    request: Request, ctx: SessionContext, session: AgentSessionInfo, ask_id: str, run_id: str
) -> tuple[ChatSearchPass | None, str]:
    """Claim the reply an answer starts, for `run_id`: its pass, and what jerv is told. The words
    are ours, from the stored answer; what the client sent beside the id is ignored. 409 when
    there is nothing to claim."""
    asks = _asks(request)
    answer = await asks.claim(ctx, ask_id, session.id, run_id) if may_ask(session) else None
    ask = await asks.get(ctx, ask_id) if answer is not None else None
    if answer is None or ask is None:
        raise HTTPException(status_code=409, detail="this approval can't be used; ask again")
    if answer == "no":
        return None, (
            "(System note, not owner input. The owner chose not to let you look in past chats."
            " Answer the last message without them, and don't ask for them again.)"
        )
    scope = "for this one reply" if answer == "once" else "for the rest of this conversation"
    return (
        ChatSearchPass(
            "claimed", ask_id=ask_id, calls_left=MAX_CALLS_ONCE if answer == "once" else None
        ),
        "(System note, not owner input. The owner allowed you to look in past chats,"
        f" {scope}. Make the search you asked for with search_chats now, then answer.)",
    )


def searching(app_state: Any, session_ids: Collection[str]) -> bool:
    """Whether a turn that can search past chats is running in one of these chats. What it found
    is not in the stored transcript until it ends, so no public link may be made meanwhile. A
    scheduled task's run is no live turn, and its task may let it search, so any run still
    writing one of these chats counts too."""
    runner = getattr(app_state, "task_runner", None)
    if runner is not None and any(runner.holds_chat(sid) for sid in session_ids):
        return True
    return any(
        getattr(live, "past_chats", False)
        and not getattr(live, "done", True)
        and getattr(live, "session_id", None) in session_ids
        for live in getattr(app_state, "live_turns", {}).values()
    )
