"""The box's medical tables in Settings (docs/reference/MEDICAL_REFS.md): list RxNorm and
MedlinePlus with their state, download or update one, remove one, and search them. The same
shape as the Food page's `/api/food/refs`, so the PWA operates them with no shell step."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import SessionMakerDep, ctx_for
from jbrain.db.session import SessionContext
from jbrain.medical import refs
from jbrain.storage import BlobStore

router = APIRouter(prefix="/medical/refs", dependencies=[Depends(owner_only)])


class MedicalSourceOut(BaseModel):
    id: str
    title: str
    license: str
    size_bytes: int
    state: str
    bytes_done: int
    bytes_total: int
    rows: int
    release: str
    error: str
    finished_at: str | None


class MedicineOut(BaseModel):
    rxcui: str
    tty: str
    name: str
    ingredients: str
    brands: str
    products: str


class ConditionOut(BaseModel):
    id: str
    title: str
    also_called: str
    summary: str
    url: str


class LookupOut(BaseModel):
    medicines: list[MedicineOut]
    conditions: list[ConditionOut]


def _imports(request: Request) -> refs.Imports:
    state = request.app.state
    if not hasattr(state, "medical_ref_imports"):
        state.medical_ref_imports = refs.Imports()
    return cast(refs.Imports, state.medical_ref_imports)


def _source(source: str) -> refs.MedSource:
    found = refs.BY_ID.get(source)
    if found is None:
        raise HTTPException(status_code=404, detail="no such medical reference")
    return found


def _shown_state(stored: str, busy: bool) -> str:
    running = stored in ("downloading", "importing")
    if busy:
        return stored if running else "downloading"
    # A row left mid-download by a task that is gone is not running; only this process's is.
    return "failed" if running else stored


async def _out(
    maker: SessionMakerDep, ctx: SessionContext, imports: refs.Imports
) -> list[MedicalSourceOut]:
    states = await refs.states(maker, ctx)
    out = []
    for src in refs.BY_ID.values():
        s = states[src.id]
        out.append(
            MedicalSourceOut(
                id=src.id,
                title=src.title,
                license=src.license,
                size_bytes=src.expected,
                state=_shown_state(s.state, imports.busy(src.id)),
                bytes_done=s.bytes_done,
                bytes_total=s.bytes_total,
                rows=s.rows,
                release=s.release,
                error=s.error,
                finished_at=s.finished_at,
            )
        )
    return out


@router.get("")
async def list_sources(
    request: Request, principal: PrincipalDep, maker: SessionMakerDep
) -> list[MedicalSourceOut]:
    return await _out(maker, ctx_for(principal), _imports(request))


@router.get("/lookup")
async def lookup(
    principal: PrincipalDep,
    maker: SessionMakerDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
) -> LookupOut:
    ctx = ctx_for(principal)
    medicines = await refs.lookup_medicines(maker, ctx, q)
    conditions = await refs.lookup_conditions(maker, ctx, q)
    return LookupOut(
        medicines=[
            MedicineOut(
                rxcui=m.rxcui,
                tty=m.tty,
                name=m.name,
                ingredients=m.ingredients,
                brands=m.brands,
                products=m.products,
            )
            for m in medicines
        ],
        conditions=[
            ConditionOut(
                id=c.topic_id,
                title=c.title,
                also_called=c.also_called,
                summary=c.summary,
                url=c.url,
            )
            for c in conditions
        ],
    )


@router.post("/{source}", status_code=202)
async def install(
    source: str, request: Request, principal: PrincipalDep, maker: SessionMakerDep
) -> list[MedicalSourceOut]:
    src = _source(source)
    imports = _imports(request)
    blobs = cast(BlobStore, request.app.state.blob_store.namespace(refs.BLOB_NAMESPACE))
    imports.start(maker, ctx_for(principal), blobs, src.id)
    return await _out(maker, ctx_for(principal), imports)


@router.delete("/{source}", status_code=204)
async def remove(
    source: str, request: Request, principal: PrincipalDep, maker: SessionMakerDep
) -> Response:
    src = _source(source)
    if _imports(request).busy(src.id):
        raise HTTPException(status_code=409, detail="that download is still running")
    await refs.remove(maker, ctx_for(principal), src.id)
    return Response(status_code=204)
