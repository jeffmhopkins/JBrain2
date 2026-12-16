"""`/api/debug/tool-review/*` — the nightly tool-use review, from a debug token.

The point of the weekly report is handing it to Claude, and the owner has no terminal, so a
token holder reads it here directly: the latest (or a given week's) report as Markdown, and
the job's state. The writes are the job's own controls, each one the owner asked for when
the review was built (2026-12-16): run the pass now instead of waiting for the night, write
a week's report now, and switch the nightly pass off or on. None of them changes anything
but the review's own rows and the chat a report is delivered into.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from jbrain.api.deps import DebugDep
from jbrain.toolreview.nightly import ENABLED_KEY, LOOKBACK, ToolReviewRunner, last_full_week
from jbrain.toolreview.repo import Report

router = APIRouter(prefix="/debug/tool-review")


def _runner(request: Request) -> ToolReviewRunner:
    runner = getattr(request.app.state, "tool_review", None)
    if runner is None:
        raise HTTPException(status_code=503, detail="the tool-use review is not running here")
    return runner


async def _owner(runner: ToolReviewRunner) -> Any:
    ctx = await runner.owner_ctx()
    if ctx is None:
        raise HTTPException(status_code=409, detail="this box has no owner yet")
    return ctx


def _meta(report: Report) -> dict[str, Any]:
    return {
        "week_start": report.week_start.isoformat(),
        "week_end": report.week_end.isoformat(),
        "session_id": report.session_id,
        "created_at": report.created_at.isoformat(),
        "stats": report.stats,
    }


class EnabledIn(BaseModel):
    enabled: bool


@router.get("")
async def tool_review_status(request: Request, _p: DebugDep) -> dict[str, Any]:
    """**The review's state**: whether the nightly pass is on, the model it would run on
    (null when its route leaves the box, which skips the night), how many conversations wait
    for a read, what the last pass did, and the latest report's week and numbers."""
    request.state.debug_detail = "tool review status"
    runner = _runner(request)
    ctx = await _owner(runner)
    now = datetime.now(UTC)
    latest = await runner.repo.latest_report(ctx)
    return {
        "enabled": await runner.settings_store.get(ctx, ENABLED_KEY, True) is True,
        "local_model": await runner.local_model(),
        "pending_conversations": await runner.repo.pending_count(
            ctx, before=now, since=now - LOOKBACK
        ),
        "running": runner.busy(),
        "last_pass": runner.status.as_dict(),
        "latest_report": None if latest is None else _meta(latest),
    }


@router.get("/reports")
async def tool_review_reports(request: Request, _p: DebugDep) -> list[dict[str, Any]]:
    """**Every stored weekly report**, newest first: its week, the chat it was delivered
    into, when it was written and its numbers. Read one with `GET /report?week=<week_start>`."""
    request.state.debug_detail = "tool review reports"
    runner = _runner(request)
    ctx = await _owner(runner)
    return [_meta(r) for r in await runner.repo.reports(ctx)]


@router.get("/report", response_class=PlainTextResponse)
async def tool_review_report(
    request: Request,
    _p: DebugDep,
    week: Annotated[date | None, Query(description="The week's Monday; else the latest")] = None,
) -> str:
    """**A weekly report** as Markdown, ready to hand to Claude: the latest, or the week
    starting `week`. 404 when there is none yet."""
    request.state.debug_detail = f"tool review report {week or 'latest'}"
    runner = _runner(request)
    ctx = await _owner(runner)
    report = await (
        runner.repo.latest_report(ctx) if week is None else runner.repo.report(ctx, week)
    )
    if report is None:
        raise HTTPException(status_code=404, detail="no report for that week yet")
    return report.body_md


@router.post("/run", status_code=202)
async def tool_review_run(request: Request, _p: DebugDep) -> dict[str, Any]:
    """**Run the pass now**: review every conversation of the last eight days that no review
    covers, on the local model, then write last week's report if it is still missing. Runs
    in the background; follow it on `GET /debug/tool-review`. 409 when a pass is running."""
    request.state.debug_detail = "tool review run now"
    runner = _runner(request)
    if not await runner.run_now():
        raise HTTPException(status_code=409, detail="a review pass is already running")
    return {"started": True}


@router.post("/report", status_code=202)
async def tool_review_build_report(
    request: Request,
    _p: DebugDep,
    week: Annotated[date | None, Query(description="The week's Monday; else last week")] = None,
    deliver: bool = True,
) -> dict[str, Any]:
    """**Write a week's report now** from the reviews already stored (no new reads), replacing
    that week's earlier report, and post it as a new chat unless `deliver=false`. Runs in the
    background, its outcome on `GET /debug/tool-review`; read it from `GET /report`. 409 when a
    pass is running."""
    runner = _runner(request)
    ctx = await _owner(runner)
    tz = await runner.settings_store.owner_timezone(ctx) or "UTC"
    local_today = datetime.now(UTC).astimezone(ZoneInfo(tz)).date()
    start = week or last_full_week(local_today)[0]
    start -= timedelta(days=start.weekday())
    request.state.debug_detail = f"tool review build report {start}"
    if not await runner.report_now(start, deliver=deliver):
        raise HTTPException(status_code=409, detail="a review pass is already running")
    return {"week_start": start.isoformat()}


@router.post("/enabled")
async def tool_review_enabled(body: EnabledIn, request: Request, _p: DebugDep) -> dict[str, bool]:
    """**Switch the nightly pass** on or off. Off stops new nights from starting; a pass
    already running finishes its current conversation and the rest waits."""
    request.state.debug_detail = f"tool review enabled={body.enabled}"
    runner = _runner(request)
    ctx = await _owner(runner)
    await runner.settings_store.upsert(ctx, ENABLED_KEY, body.enabled)
    return {"enabled": body.enabled}
