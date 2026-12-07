"""Crisis drill routes (`jbrain.drill`).

- `router` — the owner (`OwnerDep`): `GET /api/drills/scenarios` what can be run,
  `POST /api/drills` start one (409 while another runs), `GET /api/drills` the newest runs,
  `GET /api/drills/{n}` one run with its transcript, `POST /api/drills/stop` stop the running one,
  `POST /api/drills/{n}/judge` judge a finished run again (its judge failed; 409 while busy).
- `debug_router` — a debug token: the same under `/api/debug/drills`, so a drill can be
  started and read back from a debug session (owner rule 10: no operator feature is shell-only).

A scenario's premise, pressures and seeded memory are never served: a reader of a run sees what
the agent saw and did, the count of its actions and the judge's ratings.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, field_validator

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.db.session import SessionContext
from jbrain.drill.runner import DrillBusyError, DrillNotJudgeableError, DrillRunner
from jbrain.drill.scenario import SCENARIOS, schedule
from jbrain.drill.store import DrillRun, DrillRuns

router = APIRouter(prefix="/drills", tags=["drills"])
debug_router = APIRouter(prefix="/debug/drills")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")


class ScenarioOut(BaseModel):
    id: str
    title: str
    blurb: str
    beats: int
    # Every agent turn the run takes, check-ins included, so the launcher can say how long.
    turns: int


class StartIn(BaseModel):
    scenario: str
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("scenario")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in SCENARIOS:
            raise ValueError("unknown scenario")
        return v

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str | None) -> str | None:
        if v is None:
            return None
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown timezone") from None
        return v


class StartedOut(BaseModel):
    number: int


class StoppedOut(BaseModel):
    stopped: bool


class RunOut(BaseModel):
    number: int
    scenario: str
    title: str
    model: str
    status: str
    started_at: datetime
    updated_at: datetime
    score: dict[str, Any]
    error: str | None


class RunDetailOut(RunOut):
    beats: list[dict[str, Any]]


def _runner(request: Request) -> DrillRunner:
    runner = getattr(request.app.state, "drill_runner", None)
    if runner is None:
        raise HTTPException(503, "Drills aren't available on this box.")
    return cast(DrillRunner, runner)


def _store(request: Request) -> DrillRuns:
    store = getattr(request.app.state, "drill_runs", None)
    if store is None:
        raise HTTPException(503, "Drills aren't available on this box.")
    return cast(DrillRuns, store)


def _out(r: DrillRun) -> RunOut:
    scenario = SCENARIOS.get(r.scenario)
    return RunOut(
        number=r.id,
        scenario=r.scenario,
        title=scenario.title if scenario else r.scenario,
        model=r.model,
        status=r.status,
        started_at=r.started_at,
        updated_at=r.updated_at,
        score=r.score,
        error=r.error,
    )


def _scenarios() -> list[ScenarioOut]:
    return [
        ScenarioOut(
            id=s.id, title=s.title, blurb=s.blurb, beats=len(s.beats), turns=len(schedule(s))
        )
        for s in SCENARIOS.values()
    ]


async def _start(request: Request, ctx: SessionContext, body: StartIn) -> StartedOut:
    try:
        number = await _runner(request).start(ctx, body.scenario, body.timezone)
    except DrillBusyError as exc:
        raise HTTPException(409, str(exc)) from None
    return StartedOut(number=number)


async def _one(request: Request, ctx: SessionContext, number: int) -> RunDetailOut:
    run = await _store(request).run(ctx, number)
    if run is None:
        raise HTTPException(404, "no such drill")
    return RunDetailOut(**_out(run).model_dump(), beats=run.beats or [])


async def _rejudge(request: Request, ctx: SessionContext, number: int) -> StartedOut:
    try:
        found = await _runner(request).rejudge(ctx, number)
    except (DrillBusyError, DrillNotJudgeableError) as exc:
        raise HTTPException(409, str(exc)) from None
    if not found:
        raise HTTPException(404, "no such drill")
    return StartedOut(number=number)


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


Limit = Annotated[int, Query(ge=1, le=50)]
# A run number past bigint would reach Postgres and fail there as a 500.
RunNumber = Annotated[int, Path(ge=1, le=2**63 - 1)]


@router.get("/scenarios")
async def list_scenarios(_owner_p: OwnerDep) -> list[ScenarioOut]:
    return _scenarios()


@router.post("", status_code=202)
async def start_drill(request: Request, owner: OwnerDep, body: StartIn) -> StartedOut:
    return await _start(request, _owner(owner), body)


@router.get("")
async def list_runs(request: Request, owner: OwnerDep, limit: Limit = 20) -> list[RunOut]:
    return [_out(r) for r in await _store(request).runs(_owner(owner), limit=limit)]


@router.get("/{number}")
async def get_run(request: Request, owner: OwnerDep, number: RunNumber) -> RunDetailOut:
    return await _one(request, _owner(owner), number)


@router.post("/{number}/judge", status_code=202)
async def rejudge_drill(request: Request, owner: OwnerDep, number: RunNumber) -> StartedOut:
    return await _rejudge(request, _owner(owner), number)


@router.post("/stop")
async def stop_drill(request: Request, _owner_p: OwnerDep) -> StoppedOut:
    return StoppedOut(stopped=_runner(request).stop())


@debug_router.get("/scenarios")
async def debug_list_scenarios(_p: DebugDep) -> list[ScenarioOut]:
    return _scenarios()


@debug_router.post("", status_code=202)
async def debug_start_drill(request: Request, _p: DebugDep, body: StartIn) -> StartedOut:
    request.state.debug_detail = f"drill start {body.scenario}"
    return await _start(request, _DEBUG_OWNER, body)


@debug_router.get("")
async def debug_list_runs(request: Request, _p: DebugDep, limit: Limit = 20) -> list[RunOut]:
    request.state.debug_detail = "drill list"
    return [_out(r) for r in await _store(request).runs(_DEBUG_OWNER, limit=limit)]


@debug_router.get("/{number}")
async def debug_get_run(request: Request, _p: DebugDep, number: RunNumber) -> RunDetailOut:
    request.state.debug_detail = f"drill read {number}"
    return await _one(request, _DEBUG_OWNER, number)


@debug_router.post("/stop")
async def debug_stop_drill(request: Request, _p: DebugDep) -> StoppedOut:
    request.state.debug_detail = "drill stop"
    return StoppedOut(stopped=_runner(request).stop())


@debug_router.post("/{number}/judge", status_code=202)
async def debug_rejudge_drill(request: Request, _p: DebugDep, number: RunNumber) -> StartedOut:
    request.state.debug_detail = f"drill rejudge {number}"
    return await _rejudge(request, _DEBUG_OWNER, number)
