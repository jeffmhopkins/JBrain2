"""`GET /api/debug/chat-relays`: messages between the owner's chats, for a debug token
(docs/archive/CROSS_CHAT_MESSAGES_PLAN.md §7).

The owner has no terminal (CLAUDE.md #10), so a stuck message ("Working" for an hour, a reply
that never came back) is diagnosed here: each row's states, its runs and its two chats. Read
only. The words and the reply are clipped: this is for where a message stands, and the owner
reads the words in the chats themselves.
"""

from __future__ import annotations

from typing import Annotated, Any, get_args

from fastapi import APIRouter, HTTPException, Query, Request

from jbrain.agent.chat_relays import ChatRelays, Relay, State
from jbrain.api.deps import DebugDep
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext

router = APIRouter(prefix="/debug/chat-relays")

CLIP = 160
STATES: tuple[str, ...] = get_args(State)


def _clip(text: str | None) -> str | None:
    if text is None:
        return None
    return text if len(text) <= CLIP else text[:CLIP] + "…"


def _row(relay: Relay) -> dict[str, Any]:
    return {
        "id": relay.id,
        "from": {"id": relay.from_session_id, "title": relay.from_title},
        "to": {"id": relay.to_session_id, "title": relay.to_title},
        "state": relay.state,
        "answer": relay.answer,
        "sent_by": relay.sent_by,
        "read_run_id": relay.read_run_id,
        "reply_state": relay.reply_state,
        "asked_at": relay.asked_at.isoformat() if relay.asked_at else None,
        "answered_at": relay.answered_at.isoformat() if relay.answered_at else None,
        "words": _clip(relay.words),
        "reply": _clip(relay.reply_text),
    }


@router.get("")
async def list_relays(
    request: Request,
    _p: DebugDep,
    state: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """The newest messages, all chats, optionally one state; newest first."""
    if state is not None and state not in STATES:
        raise HTTPException(status_code=422, detail=f"state is one of {', '.join(STATES)}")
    pid = await owner_principal_id(request.app.state.session_maker)
    if pid is None:
        raise HTTPException(status_code=409, detail="this box has no owner yet")
    owner = SessionContext(principal_id=str(pid), principal_kind="owner")
    request.state.debug_detail = f"chat-relays {state or 'all'}"
    rows = await ChatRelays(request.app.state.session_maker).recent(owner, state=state, limit=limit)
    return {"status": "ok", "relays": [_row(r) for r in rows]}
