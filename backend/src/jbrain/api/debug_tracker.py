"""`/api/debug/tracker-notes`: the food tracker purge, for a debug-token holder.

The same action as the owner's `POST /api/food/tracker-notes/purge` (FOOD_TRACKER_PLAN.md
§3), here because the owner has no terminal (CLAUDE.md #10) and hands a token to whoever
is tidying his box. GET is the dry run and changes nothing; only POST with `apply=true`
deletes.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request

from jbrain.analysis.tracker_purge import purge_tracker_artifacts
from jbrain.api.deps import DebugDep
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext

router = APIRouter(prefix="/debug/tracker-notes")


async def _owner(request: Request) -> SessionContext:
    pid = await owner_principal_id(request.app.state.session_maker)
    if pid is None:
        raise HTTPException(status_code=409, detail="this box has no owner yet")
    return SessionContext(principal_id=str(pid), principal_kind="owner")


@router.get("")
async def tracker_notes_dry_run(request: Request, _p: DebugDep) -> dict[str, Any]:
    """What the purge would clear, counted; nothing is changed."""
    request.state.debug_detail = "tracker-notes dry run"
    report = await purge_tracker_artifacts(
        request.app.state.session_maker, await _owner(request), dry_run=True
    )
    return {"status": "ok", **report.as_dict()}


@router.post("/purge")
async def tracker_notes_purge(
    request: Request, _p: DebugDep, apply: Annotated[bool, Query()] = False
) -> dict[str, Any]:
    """Clear the tracker notes' graph artifacts; without `apply=true` this is the dry run."""
    request.state.debug_detail = f"tracker-notes purge apply={apply}"
    report = await purge_tracker_artifacts(
        request.app.state.session_maker, await _owner(request), dry_run=not apply
    )
    return {"status": "ok", **report.as_dict()}
