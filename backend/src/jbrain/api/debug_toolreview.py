"""`/api/debug/tool-review/*` — the tool-use review's reports and state, from a debug token.

The point of the weekly report is handing it to Claude, and the owner has no terminal, so a
token holder reads it here directly: the latest (or a given week's) report as Markdown, and the
review's state. The review itself is a pair of workflow actions the worker runs; its schedule,
on/off switch and run history live on Ops -> Automations. The two writes here (asked for when
the review was built, 2026-12-16) fire those automations as run-now does, or queue a custom
report rewrite: review now, and rewrite a week's report.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from jbrain import queue
from jbrain.api.deps import DebugDep
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext
from jbrain.toolreview.judge import TASK
from jbrain.toolreview.nightly import (
    LOOKBACK,
    QUIET,
    REPORT_ACTION,
    REPORT_TRIGGER_ID,
    REVIEW_TRIGGER_ID,
)
from jbrain.toolreview.repo import Report, ToolReviewRepo
from jbrain.workflow import scheduler

router = APIRouter(prefix="/debug/tool-review")


def _repo(request: Request) -> ToolReviewRepo:
    repo = getattr(request.app.state, "tool_review_repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="the tool-use review is not set up here")
    return repo


async def _owner(request: Request) -> SessionContext:
    pid = await owner_principal_id(request.app.state.session_maker)
    if pid is None:
        raise HTTPException(status_code=409, detail="this box has no owner yet")
    return SessionContext(principal_id=str(pid), principal_kind="owner")


def _meta(report: Report) -> dict[str, Any]:
    return {
        "week_start": report.week_start.isoformat(),
        "week_end": report.week_end.isoformat(),
        "session_id": report.session_id,
        "created_at": report.created_at.isoformat(),
        "stats": report.stats,
    }


@router.get("")
async def tool_review_status(request: Request, _p: DebugDep) -> dict[str, Any]:
    """**The review's state**: the model it runs on (null when its route leaves the box,
    which skips the run), how many conversation stretches wait for a read, and the latest
    report's week and numbers. Its schedule and run history are on Ops -> Automations."""
    request.state.debug_detail = "tool review status"
    repo = _repo(request)
    ctx = await _owner(request)
    before = datetime.now(UTC) - QUIET
    provider, model = await request.app.state.llm_router.effective_spec(TASK)
    latest = await repo.latest_report(ctx)
    return {
        "local_model": model if provider == "local" else None,
        "pending_conversations": await repo.pending_count(
            ctx, before=before, since=before - LOOKBACK
        ),
        "latest_report": None if latest is None else _meta(latest),
    }


@router.get("/reports")
async def tool_review_reports(request: Request, _p: DebugDep) -> list[dict[str, Any]]:
    """**Every stored weekly report**, newest first: its week, the chat it was delivered
    into, when it was written and its numbers. Read one with `GET /report?week=<week_start>`."""
    request.state.debug_detail = "tool review reports"
    repo = _repo(request)
    return [_meta(r) for r in await repo.reports(await _owner(request))]


@router.get("/report", response_class=PlainTextResponse)
async def tool_review_report(
    request: Request,
    _p: DebugDep,
    week: Annotated[date | None, Query(description="The week's Monday; else the latest")] = None,
) -> str:
    """**A weekly report** as Markdown, ready to hand to Claude: the latest, or the week
    starting `week`. 404 when there is none yet."""
    request.state.debug_detail = f"tool review report {week or 'latest'}"
    repo = _repo(request)
    ctx = await _owner(request)
    report = await (repo.latest_report(ctx) if week is None else repo.report(ctx, week))
    if report is None:
        raise HTTPException(status_code=404, detail="no report for that week yet")
    return report.body_md


async def _fire(request: Request, trigger_id: str) -> dict[str, Any]:
    """Fire one of the review's seeded triggers, exactly as run-now on Ops does, so the run
    shows on Ops -> Runs. 409 when the automation is switched off."""
    try:
        fired = await scheduler.fire_trigger(
            request.app.state.session_maker,
            request.app.state.action_registry,
            trigger_id,
            require_manual=True,
        )
    except scheduler.ScheduleResolutionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"job_ids": fired.job_ids}


@router.post("/run", status_code=202)
async def tool_review_run(request: Request, _p: DebugDep) -> dict[str, Any]:
    """**Review now**: fire the `nightly_tool_review` automation (run-now on Ops), which
    reads every unreviewed conversation of the last eight days on the local model and then
    writes last week's report if it is still missing. Follow it on Ops -> Runs. 409 when the
    automation is switched off."""
    request.state.debug_detail = "tool review run now"
    _repo(request)
    return await _fire(request, REVIEW_TRIGGER_ID)


@router.post("/report", status_code=202)
async def tool_review_build_report(
    request: Request,
    _p: DebugDep,
    week: Annotated[date | None, Query(description="The week's Monday; else last week")] = None,
    deliver: bool = True,
) -> dict[str, Any]:
    """**Rewrite a week's report** from the reviews already stored (no new reads), replacing
    that week's earlier report, and post it as a new chat unless `deliver=false`. Last week
    delivered is the `tool_review_report` automation's run-now (on Ops -> Runs); another week
    or `deliver=false` queues the job directly, outside any run. Read the result from
    `GET /report`."""
    request.state.debug_detail = f"tool review build report {week or 'last week'}"
    _repo(request)
    if week is None and deliver:
        return await _fire(request, REPORT_TRIGGER_ID)
    payload: dict[str, Any] = {"deliver": deliver}
    if week is not None:
        payload["week"] = week.isoformat()
    maker = request.app.state.session_maker
    return {"job_ids": [await queue.enqueue(maker, queue.SYSTEM_CTX, REPORT_ACTION, payload)]}
