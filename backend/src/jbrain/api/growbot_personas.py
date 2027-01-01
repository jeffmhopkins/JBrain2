"""GrowBot personas on the box (docs/plans/GROWBOT_PLAN.md §2c, wave G4a): the GrowBot screen's
Personas, Body and Phones tabs and each persona's page (DESIGN.md "GrowBot — the desk robot's
screen").

- `router` — the owner (`OwnerDep`): list everything the three tabs show in one call; add a
  persona from a seed; rename, duplicate, reset, delete; edit one config region of its soul;
  export and import a soul file; save, list, restore and delete checkpoints; and pick who wears
  the body (B's *Who wears Fish*, for a persona open on any phone).
- `debug_router` — a debug token (`DebugDep`): read everything, save a checkpoint and restore
  one, so a persona can be recovered with no terminal (CLAUDE.md #10).
- `internal_router` — the GrowBot sidecar (`growbot.token`): pull and push the soul of the
  persona a phone was opened as and sync its visual memories, and read a robot's rider, all
  keyed by the phone id the sidecar signed into that phone's session, so a phone reaches only
  its own persona.

Visual memories (wave G4d) name people the camera saw, so they never leave the box: the owner
sees and deletes them here, a checkpoint keeps them, and an export leaves them out.

Every edit, restore, reset, forget and import makes an automatic checkpoint first, so each one
can be undone (a rename changes only the name, so it makes none). Every write bumps the persona's
version, so the phone holding it reloads instead of overwriting it.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, cast

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, Field

from jbrain import voice_sounds
from jbrain.api.brain import ClonesDep, relay_audio
from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.api.growbot import PHONE_RE
from jbrain.api.internal_auth import require_growbot
from jbrain.audio import voice_clones as vc
from jbrain.db.session import SessionContext
from jbrain.growbot import memories, prefs, souls
from jbrain.growbot.personas import (
    NAME_MAX,
    PHONE_RESET,
    PHONE_UNDO,
    READ_ALOUD,
    VOICE_RE,
    Checkpoint,
    Face,
    MemoriesDo,
    Memory,
    Persona,
    PersonaRepo,
)
from jbrain.growbot.souls import obj

router = APIRouter(prefix="/growbot", tags=["growbot"])
debug_router = APIRouter(prefix="/debug/growbot")
internal_router = APIRouter(prefix="/growbot", dependencies=[Depends(require_growbot)])

log = structlog.get_logger(__name__)

_SYSTEM_OWNER = SessionContext(principal_kind="owner")
_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
_UUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
_CODE = r"^gb-[A-Za-z0-9]{1,32}$"

Pid = Annotated[str, Path(pattern=_UUID)]
Cid = Annotated[str, Path(pattern=_UUID)]
Mid = Annotated[str, Path(pattern="^r[0-9a-f]{1,32}$")]
View = Annotated[int, Path(ge=0, lt=memories.MAX_VIEWS)]
Code = Annotated[str, Path(pattern=_CODE)]
Region = Annotated[str, Path(pattern="^(" + "|".join(souls.EDITABLE) + ")$")]

# What the region labels read as in an automatic checkpoint's name (the screen's words).
_REGION_LABEL = {
    "persona": "personality",
    "expression": "expression",
    "meta": "name and description",
    "dream": "dreams",
    "harness": "thinking",
    "body": "body",
    "identity": "who it is",
    "identityCore": "the bond line",
    "scratch": "right now",
    "goals": "wants",
    "log": "the diary",
}


def _repo(request: Request) -> PersonaRepo:
    return cast(PersonaRepo, request.app.state.growbot_personas)


def _owner_ctx(owner: OwnerDep) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise HTTPException(status_code=422, detail="Give it a name.")
    return name[:NAME_MAX]


# -- shapes ---------------------------------------------------------------------------------


class PersonaOut(BaseModel):
    id: str
    name: str
    version: int
    made_from: str
    # The phone holding it now (None: not open) and the last one that did.
    phone: str | None
    last_phone: str | None
    opened_at: datetime | None
    created_at: datetime
    updated_at: datetime
    checkpoints: int
    # The robot it wears, or None.
    wearing: str | None
    # How many visual memories it has.
    memories: int
    # The face its creature wears.
    face: str
    # The voice it speaks in: a tts-stt voice id, or "" for the box's default.
    voice: str
    # Its settings (growbot/prefs.py), key to value; None until its phone first sent them.
    prefs: dict[str, str] | None
    # Whether its quiet moments invite it to explore with its body (on) or keep company.
    explore: bool
    # The phone it may use the owner's notes on (brain access), or None: off.
    brain_phone: str | None = None


class MemoryOut(BaseModel):
    id: str
    kind: str
    name: str
    desc: str
    saved_at: datetime | None
    views: int
    # "human": the owner told it what this is; "agent": it decided itself.
    confirmed: str


class MemoriesOut(BaseModel):
    memories: list[MemoryOut]


class CheckpointOut(BaseModel):
    id: str
    name: str
    auto: bool
    why: str
    created_at: datetime
    # How many visual memories it keeps.
    memories: int


class PersonaDetailOut(PersonaOut):
    soul: dict[str, Any]
    checkpoint_list: list[CheckpointOut]


class PhoneOut(BaseModel):
    id: str
    label: str
    created_at: datetime
    last_seen_at: datetime


class RiderOut(BaseModel):
    code: str
    persona: str | None
    since: datetime


class OverviewOut(BaseModel):
    personas: list[PersonaOut]
    phones: list[PhoneOut]
    body: list[RiderOut]


class WrittenOut(BaseModel):
    persona: PersonaDetailOut
    # The automatic checkpoint made before the write: its id is the toast's Undo.
    checkpoint: CheckpointOut | None


def _persona_out(p: Persona) -> PersonaOut:
    return PersonaOut(
        id=p.id,
        name=p.name,
        version=p.version,
        made_from=p.made_from,
        phone=p.phone_id,
        last_phone=p.last_phone_id,
        opened_at=p.opened_at,
        created_at=p.created_at,
        updated_at=p.updated_at,
        checkpoints=p.checkpoints,
        wearing=p.wearing,
        memories=p.memories,
        face=p.face,
        voice=p.voice,
        prefs=p.prefs,
        explore=p.explore,
        brain_phone=p.brain_phone_id,
    )


def _cp_out(c: Checkpoint) -> CheckpointOut:
    return CheckpointOut(
        id=c.id, name=c.name, auto=c.auto, why=c.why, created_at=c.created_at, memories=c.memories
    )


def _saved_at(t: object) -> datetime | None:
    # The creature's own clock, in milliseconds; 0 (or nonsense) is "not known".
    if not isinstance(t, int | float) or isinstance(t, bool) or not 0 < t < 4e12:
        return None
    return datetime.fromtimestamp(t / 1000, UTC)


def _memory_out(m: Memory) -> MemoryOut:
    kind = str(m.meta.get("kind") or "object")
    return MemoryOut(
        id=m.id,
        kind="object" if kind == "thing" else kind,
        name=str(m.meta.get("name") or ""),
        desc=str(m.meta.get("desc") or ""),
        saved_at=_saved_at(m.meta.get("t")),
        views=len(m.views),
        confirmed="human" if m.meta.get("confirmed") == "human" else "agent",
    )


async def _memories(request: Request, ctx: SessionContext, pid: str) -> MemoriesOut:
    got = await _repo(request).memories(ctx, pid)
    if got is None:
        raise HTTPException(status_code=404, detail="no such persona")
    return MemoriesOut(memories=[_memory_out(m) for m in got])


def _jpeg(data: bytes | None) -> Response:
    if data is None:
        raise HTTPException(status_code=404, detail="no such view")
    # A face: kept out of every shared cache, and never sniffed as anything but a picture.
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


async def _detail(request: Request, ctx: SessionContext, p: Persona) -> PersonaDetailOut:
    cps = await _repo(request).list_checkpoints(ctx, p.id)
    return PersonaDetailOut(
        **_persona_out(p).model_dump(),
        soul=p.soul or {},
        checkpoint_list=[_cp_out(c) for c in cps],
    )


async def _get(request: Request, ctx: SessionContext, pid: str) -> Persona:
    p = await _repo(request).get_persona(ctx, pid)
    if p is None:
        raise HTTPException(status_code=404, detail="no such persona")
    return p


def _soul_error(exc: souls.SoulError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


async def _overview(request: Request, ctx: SessionContext) -> OverviewOut:
    repo = _repo(request)
    return OverviewOut(
        personas=[_persona_out(p) for p in await repo.list_personas(ctx)],
        phones=[
            PhoneOut(id=f.id, label=f.label, created_at=f.created_at, last_seen_at=f.last_seen_at)
            for f in await repo.list_phones(ctx)
        ],
        body=[
            RiderOut(code=r.code, persona=r.persona_id, since=r.since)
            for r in await repo.riders(ctx)
        ],
    )


async def _written(
    request: Request,
    ctx: SessionContext,
    pid: str,
    soul: dict[str, Any],
    before: tuple[str, str] | None,
    name: str | None = None,
    expect: int | None = None,
    mems: MemoriesDo = "keep",
) -> WrittenOut:
    done = await _repo(request).write_soul(
        ctx, pid, soul, name=name, before=before, expect=expect, memories=mems
    )
    if done is None:
        raise HTTPException(status_code=404, detail="no such persona")
    if done == "stale":
        raise HTTPException(
            status_code=409,
            detail=(
                "It changed on its phone while you were editing. Nothing was saved — close this "
                "and open it again to see what it wrote."
            ),
        )
    persona, cp = done
    return WrittenOut(
        persona=await _detail(request, ctx, persona),
        checkpoint=_cp_out(cp) if cp is not None else None,
    )


async def _restore(request: Request, ctx: SessionContext, pid: str, cid: str) -> WrittenOut:
    cp = await _repo(request).get_checkpoint(ctx, cid)
    if cp is None or cp.persona_id != pid.lower() or cp.soul is None:
        raise HTTPException(status_code=404, detail="no such checkpoint")
    before = (f"Before restoring “{cp.name}”"[:80], "made before a restore")
    return await _written(request, ctx, pid, cp.soul, before, mems=("from", cp.id))


async def _save_cp(request: Request, ctx: SessionContext, pid: str, name: str) -> CheckpointOut:
    label = " ".join(name.split())
    if not label:
        raise HTTPException(status_code=422, detail="Name the checkpoint.")
    cp = await _repo(request).save_checkpoint(ctx, pid, label)
    if cp is None:
        raise HTTPException(status_code=404, detail="no such persona")
    return _cp_out(cp)


# -- the owner ------------------------------------------------------------------------------


class NewPersonaIn(BaseModel):
    name: str = Field(max_length=200)
    # A checkpoint whose personality the new persona starts from; None is a fresh creature.
    seed: str | None = Field(default=None, pattern=_UUID)


class RenameIn(BaseModel):
    # Any of: a new name, a new face, a new voice ("" goes back to the box's default).
    name: str | None = Field(default=None, max_length=200)
    face: Face | None = None
    voice: str | None = Field(default=None, pattern=VOICE_RE)
    explore: bool | None = None
    # Brain access: on binds it to the phone holding the persona now, off clears it.
    brain: bool | None = None
    # With brain on: the phone the owner saw it open on, so it binds that one or none.
    phone: str | None = Field(default=None, max_length=64)


class RegionIn(BaseModel):
    # Text for persona, dream, identity and identityCore; {name, description} for meta; a list
    # of {t, txt} for log; an object for the rest.
    value: Any
    # The version the editor loaded. A memory edit replaces lists the creature keeps adding to,
    # so one made while the phone wrote meanwhile is refused (409) rather than dropping its lines.
    base: int | None = None


class CheckpointIn(BaseModel):
    name: str = Field(max_length=200)


class ImportIn(BaseModel):
    soul: Any
    # Import as a new persona with this name, or over persona `over` (a checkpoint first).
    name: str | None = Field(default=None, max_length=200)
    over: str | None = Field(default=None, pattern=_UUID)


class RiderIn(BaseModel):
    persona: str | None = Field(default=None, pattern=_UUID)


@router.get("/personas")
async def overview(request: Request, owner: OwnerDep) -> OverviewOut:
    """Every persona, every phone that has opened GrowBot, and who wears each robot."""
    return await _overview(request, _owner_ctx(owner))


@router.post("/personas")
async def new_persona(request: Request, owner: OwnerDep, body: NewPersonaIn) -> PersonaDetailOut:
    ctx, repo = _owner_ctx(owner), _repo(request)
    name = _name(body.name)
    if body.seed is None:
        soul, made_from = souls.fresh(name), "a fresh creature"
    else:
        cp = await repo.get_checkpoint(ctx, body.seed)
        src = await repo.get_persona(ctx, cp.persona_id) if cp is not None else None
        if cp is None or cp.soul is None or src is None:
            raise HTTPException(status_code=404, detail="no such checkpoint")
        made_from = f"{src.name} — {cp.name}"
        soul = souls.seeded(name, cp.soul, f"{src.name} / {cp.name}")
    return await _detail(request, ctx, await repo.create(ctx, name, soul, made_from))


@router.get("/personas/{pid}")
async def persona_detail(request: Request, owner: OwnerDep, pid: Pid) -> PersonaDetailOut:
    ctx = _owner_ctx(owner)
    return await _detail(request, ctx, await _get(request, ctx, pid))


@router.patch("/personas/{pid}")
async def rename_persona(request: Request, owner: OwnerDep, pid: Pid, body: RenameIn) -> WrittenOut:
    """A new name (a soul write, so its phone reloads on it), a new face, voice or explore
    setting (not soul writes: the phone's poll carries them and the creature changes where it
    stands), or any mix of them."""
    if (
        body.name is None
        and body.face is None
        and body.voice is None
        and body.explore is None
        and body.brain is None
    ):
        raise HTTPException(
            status_code=422,
            detail="Give it a name, a face, a voice, an explore or a brain setting.",
        )
    # Checked before anything is saved, so a bad name writes nothing at all.
    name = _name(body.name) if body.name is not None else None
    ctx = _owner_ctx(owner)
    repo = _repo(request)
    if body.face is not None and not await repo.set_face(ctx, pid, body.face):
        raise HTTPException(status_code=404, detail="no such persona")
    if body.voice is not None and not await repo.set_voice(ctx, pid, body.voice):
        raise HTTPException(status_code=404, detail="no such persona")
    if body.explore is not None and not await repo.set_explore(ctx, pid, body.explore):
        raise HTTPException(status_code=404, detail="no such persona")
    if body.brain is not None:
        # On binds it to the phone holding the persona now: the owner turns it on with the
        # persona open on his own phone, and no other phone ever gets it.
        got = await repo.set_brain(ctx, pid, body.brain, body.phone)
        if got == "closed":
            raise HTTPException(
                status_code=409,
                detail="It isn't open on that phone now. Open it on your phone, then turn it on.",
            )
        if not got:
            raise HTTPException(status_code=404, detail="no such persona")
    p = await _get(request, ctx, pid)
    if name is None:
        return WrittenOut(persona=await _detail(request, ctx, p), checkpoint=None)
    return await _written(
        request, ctx, pid, souls.renamed(p.soul or {}, name), None, name, p.version
    )


class PrefsIn(BaseModel):
    # Lenient, as the sidecar's: growbot/prefs.py says what a setting may be.
    set: Any = None
    drop: Any = None


class PrefsVersionOut(BaseModel):
    version: int


def _patch(body: PrefsIn) -> prefs.Patch:
    try:
        return prefs.patch_from(body.set, body.drop)
    except prefs.PrefsTooBig as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except prefs.PrefsRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _patch_prefs(
    request: Request, ctx: SessionContext, pid: str, body: PrefsIn
) -> PrefsVersionOut:
    try:
        got = await _repo(request).patch_prefs(ctx, pid, _patch(body))
    except prefs.PrefsTooBig as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if got is None:
        raise HTTPException(status_code=404, detail="no such persona")
    return PrefsVersionOut(version=got)


@router.patch("/personas/{pid}/prefs")
async def patch_prefs(
    request: Request, owner: OwnerDep, pid: Pid, body: PrefsIn
) -> PrefsVersionOut:
    """Set (`set`, key to value) or clear (`drop`) the creature's settings. Not a soul write:
    its phone's poll carries the change, and the creature takes it where it stands."""
    return await _patch_prefs(request, _owner_ctx(owner), pid, body)


@router.put("/personas/{pid}/regions/{region}")
async def edit_region(
    request: Request, owner: OwnerDep, pid: Pid, region: Region, body: RegionIn
) -> WrittenOut:
    """Replace one config region; the soul as it was is checkpointed first."""
    ctx = _owner_ctx(owner)
    p = await _get(request, ctx, pid)
    try:
        soul = souls.edit_region(p.soul or {}, region, body.value)
    except souls.SoulError as exc:
        raise _soul_error(exc) from exc
    name = None
    if region == "meta":
        name = _name(str(soul["meta"]["name"]))
    before = (f"Before editing {_REGION_LABEL[region]}", "made before an edit")
    expect = p.version if body.base is None else body.base
    return await _written(request, ctx, pid, soul, before, name, expect)


@router.post("/personas/{pid}/duplicate")
async def duplicate_persona(request: Request, owner: OwnerDep, pid: Pid) -> PersonaDetailOut:
    """A copy of the whole creature, memories and visual memories, without its checkpoints."""
    ctx, repo = _owner_ctx(owner), _repo(request)
    p = await _get(request, ctx, pid)
    name = f"{p.name} copy"[:NAME_MAX]
    made = await repo.create(
        ctx,
        name,
        souls.renamed(p.soul or {}, name),
        f"copy of {p.name}",
        memories_from=p.id,
        face=cast(Face, p.face),
        voice=p.voice,
        explore=p.explore,
    )
    return await _detail(request, ctx, made)


@router.post("/personas/{pid}/reset")
async def reset_persona(request: Request, owner: OwnerDep, pid: Pid) -> WrittenOut:
    """A fresh creature, which has met nobody: its visual memories go too (upstream forgets
    them when its soul is replaced), kept by the checkpoint saved first."""
    ctx = _owner_ctx(owner)
    p = await _get(request, ctx, pid)
    return await _written(
        request,
        ctx,
        pid,
        souls.fresh(p.name),
        ("Before reset", "made before a reset"),
        mems="clear",
    )


@router.post("/personas/{pid}/forget-history")
async def forget_history(request: Request, owner: OwnerDep, pid: Pid) -> WrittenOut:
    """The creature without its history, keeping its name, its person, its personality, its
    body and the faces it knows; the checkpoint saved first keeps all of it."""
    ctx = _owner_ctx(owner)
    p = await _get(request, ctx, pid)
    soul = souls.forgotten(p.soul or {}, p.name)
    # Built from the soul as read, so a phone write in between is refused rather than lost.
    before = ("Before forgetting history", "made before a forget")
    return await _written(request, ctx, pid, soul, before, expect=p.version)


@router.delete("/personas/{pid}", status_code=204)
async def delete_persona(request: Request, owner: OwnerDep, pid: Pid) -> Response:
    """Erases the persona, its memories and its checkpoints; a body it wore stands still."""
    if not await _repo(request).delete(_owner_ctx(owner), pid):
        raise HTTPException(status_code=404, detail="no such persona")
    return Response(status_code=204)


@router.get("/personas/{pid}/export")
async def export_persona(request: Request, owner: OwnerDep, pid: Pid) -> Response:
    """The soul file, in upstream's snapshot shape. Visual memories stay on the box."""
    p = await _get(request, _owner_ctx(owner), pid)
    doc = souls.for_export(p.soul or {}, p.name)
    # ASCII only: the header is Latin-1, and a name in another script must still download.
    slug = "".join(c if c.isascii() and c.isalnum() else "-" for c in p.name.lower())
    slug = "-".join(part for part in slug.split("-") if part) or "persona"
    return Response(
        content=json.dumps(doc, ensure_ascii=False, indent=1).encode(),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{slug[:40]}-soul.json"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/personas/import")
async def import_persona(request: Request, owner: OwnerDep, body: ImportIn) -> WrittenOut:
    """A soul file, checked before anything changes: as a new persona, or over one."""
    ctx, repo = _owner_ctx(owner), _repo(request)
    try:
        soul = souls.from_file(body.soul)
    except souls.SoulError as exc:
        raise _soul_error(exc) from exc
    if body.over is not None:
        await _get(request, ctx, body.over)
        # Another creature's soul has not met the people this one saved.
        return await _written(
            request,
            ctx,
            body.over,
            soul,
            ("Before import", "made before an import"),
            mems="clear",
        )
    meta = obj(soul.get("meta"))
    name = _name(body.name or str(meta.get("name") or "") or "Imported")
    made = await repo.create(ctx, name, souls.renamed(soul, name), "a soul file")
    return WrittenOut(persona=await _detail(request, ctx, made), checkpoint=None)


@router.post("/personas/{pid}/checkpoints")
async def save_checkpoint(
    request: Request, owner: OwnerDep, pid: Pid, body: CheckpointIn
) -> CheckpointOut:
    return await _save_cp(request, _owner_ctx(owner), pid, body.name)


@router.post("/personas/{pid}/checkpoints/{cid}/restore")
async def restore_checkpoint(request: Request, owner: OwnerDep, pid: Pid, cid: Cid) -> WrittenOut:
    """The checkpoint becomes the persona; the soul as it was is checkpointed first."""
    return await _restore(request, _owner_ctx(owner), pid, cid)


class DeletedOut(BaseModel):
    deleted: int


# Before the `{cid}` route, which would otherwise take "automatic" and refuse it as no uuid.
@router.delete("/personas/{pid}/checkpoints/automatic")
async def delete_automatic(request: Request, owner: OwnerDep, pid: Pid) -> DeletedOut:
    """Every automatic checkpoint at once; the named ones stay."""
    n = await _repo(request).delete_automatic(_owner_ctx(owner), pid)
    if n is None:
        raise HTTPException(status_code=404, detail="no such persona")
    return DeletedOut(deleted=n)


@router.delete("/personas/{pid}/checkpoints/{cid}", status_code=204)
async def delete_checkpoint(request: Request, owner: OwnerDep, pid: Pid, cid: Cid) -> Response:
    """Gone for good: unlike every other write, nothing is checkpointed first."""
    if not await _repo(request).delete_checkpoint(_owner_ctx(owner), pid, cid):
        raise HTTPException(status_code=404, detail="no such checkpoint")
    return Response(status_code=204)


@router.get("/personas/{pid}/memories")
async def list_memories(request: Request, owner: OwnerDep, pid: Pid) -> MemoriesOut:
    """Its visual memories, newest first (the persona page's Memories tab)."""
    return await _memories(request, _owner_ctx(owner), pid)


@router.get("/personas/{pid}/memories/{mid}/views/{i}")
async def memory_view(request: Request, owner: OwnerDep, pid: Pid, mid: Mid, i: View) -> Response:
    return _jpeg(await _repo(request).memory_view(_owner_ctx(owner), pid, mid, i))


@router.delete("/personas/{pid}/memories/{mid}", status_code=204)
async def forget_memory(request: Request, owner: OwnerDep, pid: Pid, mid: Mid) -> Response:
    """It forgets that face or thing; the phone holding it forgets it at its next sync. A
    checkpoint made before still has it."""
    if not await _repo(request).forget_memory(_owner_ctx(owner), pid, mid):
        raise HTTPException(status_code=404, detail="no such memory")
    return Response(status_code=204)


@router.put("/body/{code}")
async def set_rider(request: Request, owner: OwnerDep, code: Code, body: RiderIn) -> OverviewOut:
    """Who wears robot `code` (B's *Who wears Fish*). A persona open on a phone takes the legs
    there at that phone's next check; the one it replaces carries on alone. The owner's session
    only: a phone takes the body solely by being opened wearing it."""
    ctx = _owner_ctx(owner)
    if not await _repo(request).set_rider(ctx, code, body.persona):
        raise HTTPException(status_code=404, detail="no such robot or persona")
    return await _overview(request, ctx)


# -- the debug console ----------------------------------------------------------------------


@debug_router.get("/personas")
async def debug_overview(request: Request, _p: DebugDep) -> OverviewOut:
    request.state.debug_detail = "growbot personas"
    return await _overview(request, _DEBUG_OWNER)


@debug_router.get("/personas/{pid}")
async def debug_persona(request: Request, _p: DebugDep, pid: Pid) -> PersonaDetailOut:
    request.state.debug_detail = f"growbot persona {pid}"
    return await _detail(request, _DEBUG_OWNER, await _get(request, _DEBUG_OWNER, pid))


@debug_router.get("/personas/{pid}/memories")
async def debug_memories(request: Request, _p: DebugDep, pid: Pid) -> MemoriesOut:
    # What it has saved, never the pictures: the console is for recovery, not for looking.
    request.state.debug_detail = f"growbot memories {pid}"
    return await _memories(request, _DEBUG_OWNER, pid)


@debug_router.patch("/personas/{pid}/prefs")
async def debug_patch_prefs(
    request: Request, _p: DebugDep, pid: Pid, body: PrefsIn
) -> PrefsVersionOut:
    request.state.debug_detail = f"growbot prefs {pid}"
    return await _patch_prefs(request, _DEBUG_OWNER, pid, body)


class VoiceIn(BaseModel):
    voice: str = Field(pattern=VOICE_RE)


class VoiceSetOut(BaseModel):
    voice: str


@debug_router.put("/personas/{pid}/voice")
async def debug_set_voice(request: Request, _p: DebugDep, pid: Pid, body: VoiceIn) -> VoiceSetOut:
    """A persona's voice, as its Manage tab's Voice picker sets it (CLAUDE.md #10)."""
    request.state.debug_detail = f"growbot voice {pid} {body.voice}"
    if not await _repo(request).set_voice(_DEBUG_OWNER, pid, body.voice):
        raise HTTPException(status_code=404, detail="no such persona")
    return VoiceSetOut(voice=body.voice)


@debug_router.post("/personas/{pid}/checkpoints")
async def debug_save_checkpoint(
    request: Request, _p: DebugDep, pid: Pid, body: CheckpointIn
) -> CheckpointOut:
    request.state.debug_detail = f"growbot checkpoint {pid}"
    return await _save_cp(request, _DEBUG_OWNER, pid, body.name)


@debug_router.post("/personas/{pid}/checkpoints/{cid}/restore")
async def debug_restore(request: Request, _p: DebugDep, pid: Pid, cid: Cid) -> WrittenOut:
    request.state.debug_detail = f"growbot restore {pid} {cid}"
    return await _restore(request, _DEBUG_OWNER, pid, cid)


# -- the sidecar ----------------------------------------------------------------------------

# Lenient bodies, as api/growbot.py's: any JSON object short of a right answer is refused with
# a status the sidecar can act on, never a 422 it would have to tell apart.


class PhoneIn(BaseModel):
    persona: str = ""
    phone: str = ""


class PushIn(PhoneIn):
    base: int = 0
    soul: Any = None


class DreamPicOut(BaseModel):
    ld: int
    png: str


class PulledOut(BaseModel):
    version: int
    soul: dict[str, Any]
    # The robot this persona wears now, or None: the phone drives the legs only while it is.
    wearing: str | None
    face: str
    voice: str
    # The read-aloud effects a persona following read-aloud takes (`_spoken`); {} otherwise.
    voice_fx: dict[str, float | bool] = {}
    explore: bool
    # Whether this phone may use the owner's notes (the box checks again on every call).
    brain: bool = False
    # The newest dream picture and the dream it belongs to (`scratch.lastDream.t`), for the
    # "My thoughts" card, which upstream reads from the phone's own storage.
    picture: DreamPicOut | None = None


class PushedOut(BaseModel):
    version: int


class BodyOut(BaseModel):
    persona: str | None
    phone: str | None


_PLAIN: dict[str, float | bool] = {"speed": 1.0, "pitch": 0.0, "chorus": False, "robot": False}


async def _spoken(request: Request, voice: str) -> tuple[str, dict[str, float | bool]]:
    """The voice id a persona's lines are said in, and the effects they take. A persona that
    follows read-aloud speaks in `brain_answer_voice`, at its speed and pitch and with its
    chorus and robot, read on every ask so a change in Settings is its next line; any other
    persona speaks in its own voice with that voice's own sound (Voice → the deck). An
    unreadable store is the box's default voice."""
    store = getattr(request.app.state, "settings_store", None)
    if voice != READ_ALOUD:
        if store is None:
            return voice, {}
        try:
            sound = await voice_sounds.sound_of(store, _SYSTEM_OWNER, voice)
        except Exception as exc:  # noqa: BLE001 — a settings blip is the voice plain, not silence
            log.warning("growbot.voice_sound_unavailable", error=repr(exc))
            return voice, {}
        own: dict[str, float | bool] = {
            "speed": sound.speed,
            "pitch": sound.pitch,
            "chorus": sound.chorus,
            "robot": sound.robot,
        }
        return voice, {k: v for k, v in own.items() if v != _PLAIN[k]}
    if store is None:
        return "", {}
    try:
        fx: dict[str, float | bool] = {
            "speed": await store.brain_answer_speed(_SYSTEM_OWNER),
            "pitch": await store.brain_answer_pitch(_SYSTEM_OWNER),
            "chorus": await store.brain_answer_chorus(_SYSTEM_OWNER),
            "robot": await store.brain_answer_robot(_SYSTEM_OWNER),
        }
        said = await store.brain_answer_voice(_SYSTEM_OWNER)
    except Exception as exc:  # noqa: BLE001 — a settings blip is the default voice, not silence
        log.warning("growbot.read_aloud_voice_unavailable", error=repr(exc))
        return "", {}
    # Only what changes the sound, so a plain read-aloud voice reads as plain.
    return said, {k: v for k, v in fx.items() if v != _PLAIN[k]}


def _away(why: str) -> HTTPException:
    """409 `moved` (another phone holds it: the creature shows that it has moved) or 404
    `gone` (deleted: the creature shows that)."""
    return HTTPException(status_code=404 if why == "gone" else 409, detail=why)


def _phone_ok(body: PhoneIn) -> bool:
    return bool(PHONE_RE.fullmatch(body.phone)) and len(body.persona) <= 64


@internal_router.post("/soul/pull")
async def pull_soul(request: Request, body: PhoneIn) -> PulledOut:
    """The soul of the persona this phone holds. 409 `moved` when another phone has it now,
    404 `gone` when it was deleted, 401 for a body that names no phone."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    got = await _repo(request).pull(_SYSTEM_OWNER, body.persona, body.phone)
    if isinstance(got, str):
        raise _away(got)
    voice, fx = await _spoken(request, got.voice)
    return PulledOut(
        version=got.version,
        soul=got.soul,
        wearing=got.wearing,
        face=got.face,
        voice=voice,
        voice_fx=fx,
        explore=got.explore,
        brain=got.brain,
        picture=(
            DreamPicOut(ld=got.dream_pic_ld, png=got.dream_pic)
            if got.dream_pic is not None and got.dream_pic_ld is not None
            else None
        ),
    )


class StateOut(BaseModel):
    version: int
    wearing: str | None
    # Bumped by every change to its visual memories: the phone syncs when it moves.
    memories: int
    # The face it wears: the creature changes to it where it stands.
    face: str
    # The voice it speaks in ("" is the box's default): its next line is in it.
    voice: str
    voice_fx: dict[str, float | bool] = {}
    # Bumped by every change to its settings: the phone pulls them when it moves.
    prefs: int
    # Whether its quiet moments invite it to explore: its next quiet moment reads it.
    explore: bool
    # Whether this phone may use the owner's notes now: its next turn offers the tools or not.
    brain: bool = False


@internal_router.post("/soul/state")
async def soul_state(request: Request, body: PhoneIn) -> StateOut:
    """The phone's poll, without the soul: its version (a newer one means the owner changed it;
    pull and reload) and the robot it wears. 409 `moved` and 404 `gone` as the pull."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    got = await _repo(request).pull(_SYSTEM_OWNER, body.persona, body.phone, with_soul=False)
    if isinstance(got, str):
        raise _away(got)
    voice, fx = await _spoken(request, got.voice)
    return StateOut(
        version=got.version,
        wearing=got.wearing,
        memories=got.memories,
        face=got.face,
        voice=voice,
        voice_fx=fx,
        prefs=got.prefs,
        explore=got.explore,
        brain=got.brain,
    )


class CloneLineIn(PhoneIn):
    voice: str = Field(max_length=80)
    # The line as the sidecar will have it said: its respellings are already applied.
    text: str = Field(min_length=1, max_length=2000)
    lead: int = Field(default=0, ge=0, le=2000)
    # Relay the render as tts-stt writes it, for a page that plays a reply's first line so.
    stream: bool = False


@internal_router.post("/tts/clone")
async def clone_line(request: Request, body: CloneLineIn, clones: ClonesDep) -> Response:
    """One creature line in the owner's own voice, the WAV tts-stt's `/tts/clone` renders. The
    recording a clone speaks from stays here, never with the sidecar: the sidecar names the
    persona and phone it signed the session for, and only the voice that persona is set to is
    spoken, so a phone can't make any other of the owner's voices say a word. 404 when it is not
    the persona's voice or the clone is gone, 409 `moved` when another phone holds the persona,
    503 when tts-stt fails: the sidecar then speaks the line in the box's default voice."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    clone = vc.parse_clone_id(body.voice)
    got = await _repo(request).pull(_SYSTEM_OWNER, body.persona, body.phone, with_soul=False)
    if isinstance(got, str):
        raise _away(got)
    voice, fx = await _spoken(request, got.voice)
    if clone is None or voice != body.voice:
        raise HTTPException(status_code=404, detail="not this persona's voice")
    reference = await clones.reference(_SYSTEM_OWNER, clone[0])
    if reference is None:
        raise HTTPException(status_code=404, detail="no such voice")
    base = getattr(request.app.state, "brain_tts_base_url", "")
    if not isinstance(base, str) or not base:
        raise HTTPException(status_code=503, detail="tts service not configured")
    try:
        # Qwen3 speaks at one speed, so of read-aloud's effects a clone takes all but speed.
        params = {"lead": str(body.lead)}
        if "pitch" in fx:
            params["pitch"] = str(fx["pitch"])
        for key in ("chorus", "robot"):
            if fx.get(key) is True:
                params[key] = "1"
        if body.stream:
            params["stream"] = "1"
            render = vc.clone_body(body.text, reference, npu=clone[1], params=params)
            return await relay_audio(
                "clone", "POST", f"{base}/tts/clone", json_body=render, words=body.text
            )
        resp = await vc.render_clone(base, body.text, reference, npu=clone[1], params=params)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="tts service unreachable") from exc
    if resp.status_code != 200 or not resp.content:
        raise HTTPException(status_code=503, detail="tts failed")
    return Response(
        content=resp.content,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-TTS-Timing": resp.headers.get("X-TTS-Timing", "")},
    )


@internal_router.post("/soul/push")
async def push_soul(request: Request, body: PushIn) -> PushedOut:
    """The creature's own write. 409 `moved` (another phone holds it), 409 `newer` (the owner
    changed it; pull and reload), 404 `gone` (deleted), 413 over the soul cap, 400 for a body
    that is not a soul."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    try:
        soul = souls.from_phone(body.soul)
    except souls.SoulError as exc:
        status = 413 if isinstance(exc, souls.SoulTooBig) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    result = await _repo(request).push(_SYSTEM_OWNER, body.persona, body.phone, body.base, soul)
    if result == "gone":
        raise HTTPException(status_code=404, detail="gone")
    if isinstance(result, str):
        raise HTTPException(status_code=409, detail=result)
    return PushedOut(version=result)


# How long the phone's own undo of its reset lasts (plan U1, the ledger's "reset his brain").
# PHONE_RESET's why marks the checkpoint as one a phone may undo; the owner's are never.
PHONE_UNDO_S = 600


class ResetIn(PhoneIn):
    op: str = ""
    # The version the page holds: an owner's edit since wins, as it does over a push.
    base: int = Field(ge=0)
    # For an undo: the checkpoint this phone's own reset returned, which the sidecar kept.
    checkpoint: str = ""


class ResetOut(BaseModel):
    version: int
    # The soul now on the box, which the page writes where its other tabs read it: upstream's
    # `brainAt` guard reloads one still running the brain it had.
    soul: dict[str, Any]
    checkpoint: str
    # Seconds left of the undo, counted from the checkpoint as the undo's own check is.
    undo_s: int


def _same_uuid(a: str, b: str) -> bool:
    try:
        return uuid.UUID(a) == uuid.UUID(b)
    except ValueError:
        return False


@internal_router.post("/soul/reset")
async def phone_reset(request: Request, body: ResetIn) -> ResetOut:
    """The creature's own "reset his brain", and its undo. Only the phone holding the persona,
    only from the version it holds (409 `newer` otherwise), and an undo only of a phone reset of
    this persona from the last PHONE_UNDO_S seconds (404 `gone` otherwise, the same as a
    checkpoint that is not there). Each write checkpoints first, as every owner write does, in
    the phone's own bucket (personas.PHONE_KEEP)."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    if body.op not in ("reset", "undo"):
        raise HTTPException(status_code=400, detail="reset or undo")
    repo = _repo(request)
    got = await repo.pull(_SYSTEM_OWNER, body.persona, body.phone)
    if isinstance(got, str):
        raise _away(got)
    if got.version != body.base:
        raise HTTPException(status_code=409, detail="newer")
    mems: MemoriesDo
    if body.op == "reset":
        p = await repo.get_persona(_SYSTEM_OWNER, body.persona)
        if p is None:
            raise _away("gone")
        now_ms = int(datetime.now(UTC).timestamp() * 1000)
        soul, before = souls.reborn(got.soul, p.name, now_ms), PHONE_RESET
        mems = "clear"
    else:
        cp = await repo.get_checkpoint(_SYSTEM_OWNER, body.checkpoint)
        age = (datetime.now(UTC) - cp.created_at).total_seconds() if cp is not None else None
        if (
            cp is None
            or age is None
            or not _same_uuid(cp.persona_id, body.persona)
            or not cp.auto
            or cp.why != PHONE_RESET[1]
            or cp.soul is None
            or not 0 <= age <= PHONE_UNDO_S
        ):
            raise _away("gone")
        soul, before = cp.soul, PHONE_UNDO
        mems = ("from", cp.id)
    done = await repo.write_soul(
        _SYSTEM_OWNER, body.persona, soul, before=before, expect=got.version, memories=mems
    )
    if done is None:
        raise _away("gone")
    if done == "stale":
        raise HTTPException(status_code=409, detail="newer")
    persona, made = done
    left = 0
    if body.op == "reset" and made is not None:
        age = (datetime.now(UTC) - made.created_at).total_seconds()
        left = max(0, int(PHONE_UNDO_S - age))
    return ResetOut(
        version=persona.version,
        soul=soul,
        checkpoint=made.id if left and made is not None else "",
        undo_s=left,
    )


@internal_router.get("/body/{code}")
async def body_rider(request: Request, code: Code) -> BodyOut:
    """Who wears robot `code` and from which phone: the relay lets only that phone drive it."""
    repo = _repo(request)
    for rider in await repo.riders(_SYSTEM_OWNER):
        if rider.code == code:
            if rider.persona_id is None:
                return BodyOut(persona=None, phone=None)
            p = await repo.get_persona(_SYSTEM_OWNER, rider.persona_id)
            return BodyOut(persona=rider.persona_id, phone=p.phone_id if p else None)
    return BodyOut(persona=None, phone=None)


class MemoryViewIn(PhoneIn):
    id: str = ""
    i: int = 0


class KeepIn(PhoneIn):
    memory: Any = None


class ForgetIn(PhoneIn):
    ids: Any = None


class PhoneMemoryOut(BaseModel):
    # The creature's own record without its pictures, field for field as it wrote it.
    id: str
    kind: Any
    name: Any
    desc: Any
    t: Any
    confirmed: Any
    namedAt: Any  # noqa: N815 — the creature's own field name
    # [{"t": when}], one per view; each picture is fetched on its own.
    views: list[dict[str, Any]]


class PhoneMemoriesOut(BaseModel):
    version: int
    memories: list[PhoneMemoryOut]


class MemoriesVersionOut(BaseModel):
    version: int


def _for_phone(m: Memory) -> PhoneMemoryOut:
    return PhoneMemoryOut(
        id=m.id,
        kind=m.meta.get("kind"),
        name=m.meta.get("name"),
        desc=m.meta.get("desc"),
        t=m.meta.get("t"),
        confirmed=m.meta.get("confirmed"),
        namedAt=m.meta.get("namedAt"),
        views=[{"t": v.get("t")} for v in m.views],
    )


@internal_router.post("/memories/list")
async def phone_memories(request: Request, body: PhoneIn) -> PhoneMemoriesOut:
    """The visual memories the box holds for the persona this phone holds, to compare with
    what the phone holds. 409 `moved` and 404 `gone` as the soul's pull."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    got = await _repo(request).phone_memories(_SYSTEM_OWNER, body.persona, body.phone)
    if isinstance(got, str):
        raise _away(got)
    return PhoneMemoriesOut(version=got[0], memories=[_for_phone(m) for m in got[1]])


@internal_router.post("/memories/view")
async def phone_memory_view(request: Request, body: MemoryViewIn) -> Response:
    """One saved view's JPEG, for a phone that lacks it. 404 `gone` when the persona was
    deleted, 404 when the view is not there."""
    if not _phone_ok(body) or not memories.ID_RE.fullmatch(body.id):
        raise HTTPException(status_code=401, detail="unauthorized")
    got = await _repo(request).phone_view(_SYSTEM_OWNER, body.persona, body.phone, body.id, body.i)
    if isinstance(got, str):
        raise _away(got)
    return _jpeg(got)


@internal_router.post("/memories/keep")
async def phone_keep(request: Request, body: KeepIn) -> MemoriesVersionOut:
    """A record the creature saved, renamed or gave another view, kept whole. 400 for one the
    box will not keep (the phone stops sending it), 413 when the persona already has
    `MAX_MEMORIES`; 409 `moved` and 404 `gone` as the soul's push."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    try:
        saved = memories.from_phone(body.memory)
    except memories.MemoryRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    got = await _repo(request).phone_keep(_SYSTEM_OWNER, body.persona, body.phone, saved)
    if got == "full":
        raise HTTPException(status_code=413, detail="full")
    if isinstance(got, str):
        raise _away(got)
    return MemoriesVersionOut(version=got)


@internal_router.post("/memories/forget")
async def phone_forget(request: Request, body: ForgetIn) -> MemoriesVersionOut:
    """Records the creature forgot (one, or all of them), gone from the box too."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    ids = body.ids
    if (
        not isinstance(ids, list)
        or len(ids) > memories.MAX_MEMORIES
        or not all(isinstance(i, str) and memories.ID_RE.fullmatch(i) for i in ids)
    ):
        raise HTTPException(status_code=400, detail="not visual memory ids")
    got = await _repo(request).phone_forget(_SYSTEM_OWNER, body.persona, body.phone, ids)
    if isinstance(got, str):
        raise _away(got)
    return MemoriesVersionOut(version=got)


class PhonePrefsIn(PhoneIn):
    set: Any = None
    drop: Any = None


class PhonePrefsOut(BaseModel):
    version: int
    # None: nobody has set any yet, so this phone keeps its own and sends them.
    prefs: dict[str, str] | None
    # The owner set these before any phone sent its own: the phone keeps its own under them.
    adopt: bool = False


@internal_router.post("/prefs/pull")
async def phone_prefs(request: Request, body: PhoneIn) -> PhonePrefsOut:
    """The settings of the persona this phone holds. 409 `moved` and 404 `gone` as the soul's
    pull."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    got = await _repo(request).phone_prefs(_SYSTEM_OWNER, body.persona, body.phone)
    if isinstance(got, str):
        raise _away(got)
    return PhonePrefsOut(version=got[0], prefs=got[1], adopt=got[2])


@internal_router.post("/prefs/push")
async def phone_patch_prefs(request: Request, body: PhonePrefsIn) -> PrefsVersionOut:
    """The creature's own change to its settings. 400 for a patch the box will not keep, 413
    past the caps; 409 `moved` and 404 `gone` as the soul's push."""
    if not _phone_ok(body):
        raise HTTPException(status_code=401, detail="unauthorized")
    patch = _patch(PrefsIn(set=body.set, drop=body.drop))
    try:
        got = await _repo(request).phone_patch_prefs(_SYSTEM_OWNER, body.persona, body.phone, patch)
    except prefs.PrefsTooBig as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if isinstance(got, str):
        raise _away(got)
    return PrefsVersionOut(version=got)
