"""The Tasks page's Upcoming section: every chat's future tasks (FUTURE_TASKS_PLAN.md §7).

Owner-only. It reads under the owner's whole context, so a firewalled chat's task shows with its
domain chip; the chat's own card routes stay in `api/sessions.py`, under the chat's scope. Where
a due task stands in the lane (waiting on its busy chat, or queued behind others) is read from
this process's live turns, the same registry the lane checks before it starts one.
"""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, Field

from jbrain.agent.future_task_board import (
    Chat,
    FutureTaskBoard,
    last_run_at,
    late_hours,
    next_run_at,
)
from jbrain.agent.future_task_turns import chat_busy
from jbrain.agent.futuretasktools import (
    MAX_LATE_HOURS,
    MAX_NOTE_CHARS,
    MAX_OPEN_BOX,
    MAX_RUNS,
    MAX_TITLE_CHARS,
    BookingRefused,
    ProposalExpired,
    owner_words,
)
from jbrain.agent.remindertools import Reminder
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for

router = APIRouter(prefix="/future-tasks", dependencies=[Depends(owner_only)])

RowState = Literal[
    "asking", "scheduled", "waiting", "queued", "running", "missed", "failed", "done"
]


def _board(request: Request) -> FutureTaskBoard:
    return cast(FutureTaskBoard, request.app.state.future_task_board)


def _key(task_id: str) -> str:
    try:
        return str(uuid.UUID(task_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="no such future task") from exc


class FutureTaskRow(BaseModel):
    """One run on the page. A repeat shows only its open run (and any missed one), with its
    cadence and the runs left counting that one."""

    id: str
    series_id: str | None = None
    session_id: str
    chat_title: str
    agent: str
    domain: str
    title: str
    note: str
    fire_at: datetime
    state: RowState
    # Its place in the lane's line while due (1 is next), for *Queued · 2nd in line*.
    place: int | None = None
    # 0 is *Skip it*; otherwise how many hours late it may still start.
    late_hours: int = 6
    late_until: datetime | None = None
    notify_done: bool = True
    every_minutes: int | None = None
    repeat_count: int | None = None
    repeat_index: int | None = None
    runs_left: int | None = None
    next_at: datetime | None = None
    last_at: datetime | None = None
    finished_at: datetime | None = None
    last_error: str | None = None
    set_by: str = "turn"
    created_at: datetime | None = None

    @classmethod
    def of(cls, r: Reminder, chat: Chat, state: RowState, place: int | None) -> "FutureTaskRow":
        repeats = r.repeats
        ran = r.finished_at is not None
        left = None
        if repeats:
            left = (r.repeat_count or 0) - r.repeat_index - (1 if ran else 0)
        return cls(
            id=r.id,
            series_id=r.series_id,
            session_id=r.session_id,
            chat_title=chat.title,
            agent=chat.agent,
            domain=chat.domain,
            title=r.title or r.message,
            note=r.prompt,
            fire_at=r.fire_at,
            state=state,
            place=place,
            late_hours=late_hours(r),
            late_until=r.late_until,
            notify_done=r.notify_done,
            every_minutes=r.every_minutes if repeats else None,
            repeat_count=r.repeat_count if repeats else None,
            repeat_index=r.repeat_index if repeats else None,
            runs_left=left,
            next_at=next_run_at(r) if repeats else None,
            last_at=last_run_at(r),
            finished_at=r.finished_at,
            last_error=r.last_error,
            set_by=r.set_by,
            created_at=r.created_at,
        )


class FutureTaskChat(BaseModel):
    session_id: str
    title: str
    agent: str
    domain: str
    # Off when the chat's Settings hide it from Tasks: its rows still run and still count.
    listed: bool
    rows: list[FutureTaskRow]


class FutureTaskBoardOut(BaseModel):
    # Soonest-due chat first, each chat's rows soonest first; hidden chats come too, marked.
    upcoming: list[FutureTaskChat]
    ran: list[FutureTaskRow]
    open: int
    max: int = MAX_OPEN_BOX
    # Rows to come in chats hidden from Tasks, for "+N in a chat you hid from Tasks · Show".
    hidden: int


_FINISHED: dict[str, RowState] = {"done": "done", "failed": "failed"}
_LIVE: frozenset[RowState] = frozenset({"waiting", "queued", "running", "scheduled", "asking"})


def _busy(request: Request, sid: str) -> bool:
    state = request.app.state
    live = getattr(state, "live_turns", None) or {}
    starting = getattr(state, "turn_starting", None) or {}
    runner = getattr(state, "task_runner", None)
    holds = bool(runner is not None and runner.holds_chat(sid))
    return chat_busy(live, starting, sid) or holds


def _states(
    request: Request, rows: list[tuple[Reminder, Chat]], now: datetime
) -> dict[str, tuple[RowState, int | None]]:
    """Each row's pill, and the lane's line: due ones in the order the lane takes them."""
    out: dict[str, tuple[RowState, int | None]] = {}
    line = 0
    for r, _chat in rows:
        state: RowState
        place = None
        if r.finished_at is not None:
            state = _FINISHED.get(r.outcome or "", "missed")
        elif r.fired_at is not None:
            state = "running"
        elif r.awaiting_approval:
            state = "asking"
        elif r.fire_at <= now:
            # The lane skips a busy chat's due task rather than waiting on it, so only the
            # ones it can take hold places in its line.
            if _busy(request, r.session_id):
                state = "waiting"
            else:
                line += 1
                place = line
                state = "queued"
        else:
            state = "scheduled"
        out[r.id] = (state, place)
    return out


@router.get("")
async def list_future_tasks(request: Request, principal: PrincipalDep) -> FutureTaskBoardOut:
    """Upcoming grouped by chat, soonest first; what ran this week; the budget; the hidden
    count. A missed or failed run stays under Upcoming for a week with its actions."""
    now = datetime.now(UTC)
    board = await _board(request).board(ctx_for(principal), now=now)
    states = _states(request, board.rows, now)
    chats: dict[str, FutureTaskChat] = {}
    ran: list[FutureTaskRow] = []
    hidden = 0
    for r, chat in board.rows:
        state, place = states[r.id]
        row = FutureTaskRow.of(r, chat, state, place)
        if state == "done":
            ran.append(row)
            continue
        if not chat.listed:
            hidden += 1
        group = chats.get(chat.id)
        if group is None:
            group = chats[chat.id] = FutureTaskChat(
                session_id=chat.id,
                title=chat.title,
                agent=chat.agent,
                domain=row.domain,
                listed=chat.listed,
                rows=[],
            )
        group.rows.append(row)
    ran.sort(key=lambda x: x.finished_at or x.fire_at, reverse=True)
    return FutureTaskBoardOut(
        upcoming=sorted(chats.values(), key=_chat_order), ran=ran, open=board.open, hidden=hidden
    )


def _chat_order(chat: FutureTaskChat) -> tuple[bool, datetime]:
    """By the chat's soonest run still to come; a chat holding only missed or failed runs goes
    after every live one, so an old miss never tops the list (mock I)."""
    live = [r.fire_at for r in chat.rows if r.state in _LIVE]
    return (not live, min(live or [r.fire_at for r in chat.rows]))


async def _row_out(request: Request, principal: Any, task_id: str) -> FutureTaskRow:
    ctx = ctx_for(principal)
    found = await _board(request).find(ctx, task_id)
    if found is None:
        raise HTTPException(status_code=404, detail="no such future task")
    r, chat = found
    # Its place in the lane is counted over the whole board, as the list reads it.
    now = datetime.now(UTC)
    rows = (await _board(request).board(ctx, now=now)).rows
    if not any(x.id == r.id for x, _ in rows):
        rows = [*rows, found]
    state, place = _states(request, rows, now)[r.id]
    return FutureTaskRow.of(r, chat, state, place)


@router.get("/{task_id}")
async def get_future_task_row(
    request: Request, principal: PrincipalDep, task_id: str
) -> FutureTaskRow:
    """One task by its id or its series' id: what the detail sheet opens on, from the page or
    from the chat's card."""
    return await _row_out(request, principal, _key(task_id))


class FutureTaskEdit(BaseModel):
    # With its offset, so "9:00 AM" is the owner's 9:00.
    fire_at: AwareDatetime | None = None
    title: str | None = Field(default=None, min_length=1, max_length=MAX_TITLE_CHARS)
    note: str | None = Field(default=None, max_length=MAX_NOTE_CHARS)
    # 0 is *Skip it*.
    late_hours: int | None = Field(default=None, ge=0, le=MAX_LATE_HOURS)
    notify_done: bool | None = None
    # A repeat's runs, only ever fewer.
    repeat_count: int | None = Field(default=None, ge=1, le=MAX_RUNS)


def _refused(exc: BookingRefused) -> HTTPException:
    return HTTPException(status_code=409, detail=owner_words(exc))


@router.patch("/{task_id}")
async def edit_future_task(
    request: Request, principal: PrincipalDep, task_id: str, body: FutureTaskEdit
) -> FutureTaskRow:
    """The detail sheet's Save. Every change is checked again: the 15-minute lead and the
    year for the last run (409 in the owner's words); a repeat may lose runs, never gain."""
    key = _key(task_id)
    title = body.title.strip() if body.title is not None else None
    if title == "":
        raise HTTPException(status_code=422, detail="A future task needs a title.")
    try:
        done = await _board(request).edit(
            ctx_for(principal),
            key,
            now=datetime.now(UTC),
            fire_at=body.fire_at,
            title=title,
            note=body.note,
            late=body.late_hours,
            notify_done=body.notify_done,
            repeat_count=body.repeat_count,
        )
    except BookingRefused as exc:
        raise _refused(exc) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no such future task still to run")
    return await _row_out(request, principal, done.id)


@router.delete("/{task_id}", status_code=204)
async def remove_future_task(request: Request, principal: PrincipalDep, task_id: str) -> None:
    """The row's ✕ and the sheet's Cancel task / Cancel series; on a missed run, Drop."""
    key = _key(task_id)
    try:
        gone = await _board(request).remove(ctx_for(principal), key, now=datetime.now(UTC))
    except BookingRefused as exc:
        raise _refused(exc) from exc
    if not gone:
        raise HTTPException(status_code=404, detail="no such future task still to run")


@router.post("/{task_id}/run")
async def run_future_task_now(
    request: Request, principal: PrincipalDep, task_id: str
) -> FutureTaskRow:
    """Run now: due at once, in the lane like any other, so it queues behind a running one.
    On a repeat it uses up the open run; the next keeps its own time."""
    key = _key(task_id)
    try:
        done = await _board(request).run_now(ctx_for(principal), key, now=datetime.now(UTC))
    except BookingRefused as exc:
        raise _refused(exc) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no such future task")
    return await _row_out(request, principal, done.id)


class FutureTaskAnswer(BaseModel):
    fire_at: AwareDatetime | None = None


async def _chat_ctx(request: Request, principal: Any, task_id: str) -> tuple[Any, str]:
    board = _board(request)
    found = await board.find(ctx_for(principal), task_id)
    if found is None:
        raise HTTPException(status_code=404, detail="no such future task waiting for you")
    resolved = await board.chat(ctx_for(principal), found[1].id)
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    return resolved[0], found[1].id


@router.post("/{task_id}/approve")
async def approve_from_tasks(
    request: Request,
    principal: PrincipalDep,
    task_id: str,
    body: FutureTaskAnswer | None = None,
) -> FutureTaskRow:
    """An ask answered from Tasks, as its card in the chat answers it: every limit again."""
    key = _key(task_id)
    ctx, sid = await _chat_ctx(request, principal, key)
    try:
        done = await _board(request).approve(
            ctx, sid, key, now=datetime.now(UTC), fire_at=body.fire_at if body else None
        )
    except ProposalExpired as exc:
        raise HTTPException(status_code=410, detail=owner_words(exc)) from exc
    except BookingRefused as exc:
        raise _refused(exc) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no such future task waiting for you")
    return await _row_out(request, principal, done.id)


@router.post("/{task_id}/decline", status_code=204)
async def decline_from_tasks(request: Request, principal: PrincipalDep, task_id: str) -> None:
    key = _key(task_id)
    ctx, sid = await _chat_ctx(request, principal, key)
    if not await _board(request).decline(ctx, sid, key):
        raise HTTPException(status_code=404, detail="no such future task waiting for you")
