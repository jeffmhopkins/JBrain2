"""Map places on the box: which states are downloaded, and download, refresh or remove one.

The Server settings "Map places" line drives these, so adding a state needs no terminal
(non-negotiable #10). A download runs in the background (`mapplaces.loader`); the screen polls
the list until the state's status leaves "loading". Owner-gated by `OwnerDep` on every route,
on top of the tables' owner-only RLS.
"""

from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from jbrain.api.deps import OwnerDep
from jbrain.api.notes import ctx_for
from jbrain.mapplaces import SqlMapPlaces, states
from jbrain.mapplaces.loader import Busy, PlaceLoader, UnknownState

router = APIRouter()


def _repo(request: Request) -> SqlMapPlaces:
    return cast(SqlMapPlaces, request.app.state.map_places)


def _loader(request: Request) -> PlaceLoader:
    return cast(PlaceLoader, request.app.state.map_places_loader)


RepoDep = Annotated[SqlMapPlaces, Depends(_repo)]
LoaderDep = Annotated[PlaceLoader, Depends(_loader)]


class RegionOut(BaseModel):
    code: str
    name: str
    status: Literal["loading", "ready", "failed"]
    release: str
    place_count: int
    error: str
    started_at: str
    finished_at: str | None


class StateOut(BaseModel):
    code: str
    name: str


class ProgressOut(BaseModel):
    step: Literal["release", "reading", "saving"]
    places: int
    # DuckDB's share of the scan done, 0-99; None while it reports none.
    percent: float | None


class MapPlacesOut(BaseModel):
    regions: list[RegionOut]
    # Every state that can be downloaded, for the picker.
    states: list[StateOut]
    busy: str
    # The running download's progress, for the bar; None when none runs.
    progress: ProgressOut | None = None


async def _status(repo: SqlMapPlaces, loader: PlaceLoader, principal: OwnerDep) -> MapPlacesOut:
    ctx = ctx_for(principal)
    regions = await repo.regions(ctx)
    # Downloads run in this process: one still "loading" while none runs here was cut off by a
    # restart, and would otherwise read as downloading forever.
    if not loader.busy and any(r.status == "loading" for r in regions):
        await repo.interrupted(ctx)
        regions = await repo.regions(ctx)
    return MapPlacesOut(
        regions=[
            RegionOut(
                code=r.code,
                name=r.name,
                status=cast(Literal["loading", "ready", "failed"], r.status),
                release=r.release,
                place_count=r.place_count,
                error=r.error,
                started_at=r.started_at.isoformat(),
                finished_at=r.finished_at.isoformat() if r.finished_at else None,
            )
            for r in regions
        ],
        states=[StateOut(code=s.code, name=s.name) for s in states()],
        busy=loader.busy,
        progress=_progress(loader),
    )


def _progress(loader: PlaceLoader) -> ProgressOut | None:
    p = loader.progress
    if p is None:
        return None
    percent = p.percent
    return ProgressOut(
        step=p.step, places=p.places, percent=None if percent is None else round(percent, 1)
    )


@router.get("/map-places")
async def list_map_places(principal: OwnerDep, repo: RepoDep, loader: LoaderDep) -> MapPlacesOut:
    return await _status(repo, loader, principal)


@router.post("/map-places/{code}", status_code=202)
async def download_map_places(
    code: str, principal: OwnerDep, repo: RepoDep, loader: LoaderDep
) -> MapPlacesOut:
    """Download a state, or refresh one already on the box from the newest release."""
    try:
        await loader.start(ctx_for(principal), code)
    except UnknownState:
        raise HTTPException(status_code=404, detail="no such state") from None
    except Busy as busy:
        raise HTTPException(
            status_code=409, detail=f"{busy} is still downloading; try again when it finishes"
        ) from None
    return await _status(repo, loader, principal)


@router.delete("/map-places/{code}")
async def remove_map_places(
    code: str, principal: OwnerDep, repo: RepoDep, loader: LoaderDep
) -> MapPlacesOut:
    if loader.busy == code:
        raise HTTPException(status_code=409, detail="that state is still downloading")
    if not await repo.remove(ctx_for(principal), code):
        raise HTTPException(status_code=404, detail="that state is not on the box")
    return await _status(repo, loader, principal)
