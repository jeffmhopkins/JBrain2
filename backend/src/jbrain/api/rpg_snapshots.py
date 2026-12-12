"""A character's save points (`rpg/snapshots.py`, migration 0293): list, look at, take, revert
to and delete them.

- `router` — the owner (`OwnerDep`), under `/api/rpg/characters/{id}/snapshots`.
- `debug_router` — the same under `/api/debug/rpg`, so a revert can be done from a debug
  session (owner rule 10).

A revert puts back the sheet, story, portrait and each campaign's log as the save point holds
them, after saving the state it replaces, so a revert is itself undone by reverting to that.
While a game that is not done seats the character the game holds their sheet, so a revert
then is refused (409), as an edit is; taking a save point is not, and takes the seat's sheet.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, HTTPException, Path, Request, Response
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.api.rpg_characters import CharacterOut, character_out, release_portrait
from jbrain.db.session import SessionContext
from jbrain.rpg import export
from jbrain.rpg.snapshots import KIND_WORDS, changes, summary
from jbrain.rpg.store import (
    SNAPSHOT_LABEL_MAX,
    CharacterRow,
    SeatedError,
    SnapshotRow,
    SqlRpg,
    StoreError,
)
from jbrain.rpg.traveller.creation import public

router = APIRouter(prefix="/rpg/characters/{number}/snapshots", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg/characters/{number}/snapshots")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")

CharacterId = Annotated[int, Path(ge=1, le=2**63 - 1)]
SnapshotId = Annotated[int, Path(ge=1, le=2**63 - 1)]


class SnapshotIn(BaseModel):
    label: str = Field(default="", max_length=SNAPSHOT_LABEL_MAX)


class SnapshotOut(BaseModel):
    id: int
    kind: str
    kind_words: str
    label: str
    pinned: bool
    campaign_id: int | None
    game_id: int | None
    created_at: datetime
    summary: dict[str, Any]


class SnapshotDetailOut(SnapshotOut):
    # What reverting would change, and the save point as the readable sheet the export prints.
    changes: list[str]
    sheet_md: str


class RevertOut(BaseModel):
    character: CharacterOut
    saved_as: int


def _rpg(request: Request) -> SqlRpg:
    store = getattr(request.app.state, "rpg", None)
    if store is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(SqlRpg, store)


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _out_snap(s: SnapshotRow) -> SnapshotOut:
    return SnapshotOut(
        id=s.id,
        kind=s.kind,
        kind_words=KIND_WORDS.get(s.kind, s.kind),
        label=s.label,
        pinned=s.pinned,
        campaign_id=s.campaign_id,
        game_id=s.game_id,
        created_at=s.created_at,
        summary=summary(s.sheet),
    )


async def _character(request: Request, ctx: SessionContext, number: int) -> CharacterRow:
    found = await _rpg(request).character(ctx, number)
    if found is None:
        raise HTTPException(404, "no such character")
    return found


async def _found(request: Request, ctx: SessionContext, number: int, snap: int) -> SnapshotRow:
    found = await _rpg(request).snapshot(ctx, number, snap)
    if found is None:
        raise HTTPException(404, "no such save point")
    return found


async def _logs(request: Request, ctx: SessionContext, row: CharacterRow) -> dict[str, list[Any]]:
    store = _rpg(request)
    out: dict[str, list[Any]] = {}
    for camp in await store.campaigns(ctx):
        if row.id in camp.character_ids:
            out[str(camp.id)] = await store.campaign_log(ctx, camp.id, row.id) or []
    return out


def _dice_out(sheet: dict[str, Any]) -> None:
    """A Traveller with dice dealt is mid-step: saved or put back there, the same hidden boards
    could be picked again once their faces are known. Held dice are already seen and bound to
    their step, so they stay as they are."""
    if sheet.get("roll"):
        raise HTTPException(409, "Finish the dice already dealt first.")


async def _list(request: Request, ctx: SessionContext, number: int) -> list[SnapshotOut]:
    await _character(request, ctx, number)
    return [_out_snap(s) for s in await _rpg(request).snapshots(ctx, number)]


async def _detail(
    request: Request, ctx: SessionContext, number: int, snap: int
) -> SnapshotDetailOut:
    row = await _character(request, ctx, number)
    s = await _found(request, ctx, number, snap)
    # While a game holds them the roster's sheet is the one it took at the start.
    seat = await _rpg(request).seated_sheet(ctx, number)
    now = row.sheet if seat is None else seat[1]
    then_row = CharacterRow(
        row.id,
        s.name,
        public(s.sheet) if row.ruleset == "traveller" else s.sheet,
        s.story,
        s.portrait_key,
        s.created_at,
        row.ruleset,
    )
    return SnapshotDetailOut(
        **_out_snap(s).model_dump(),
        changes=changes(
            summary(s.sheet),
            summary(now),
            logs_then=s.logs,
            logs_now=await _logs(request, ctx, row),
        ),
        sheet_md=export.markdown(then_row, now=s.created_at),
    )


async def _take(
    request: Request, ctx: SessionContext, number: int, body: SnapshotIn
) -> SnapshotOut:
    row = await _character(request, ctx, number)
    store = _rpg(request)
    seat = await store.seated_sheet(ctx, number)
    _dice_out(row.sheet if seat is None else seat[1])
    label = " ".join(body.label.split()) or "Saved"
    try:
        made = await store.add_snapshot(
            ctx,
            number,
            kind="manual",
            label=label,
            sheet=None if seat is None else seat[1],
            game_id=None if seat is None else seat[0],
        )
    except StoreError as exc:
        raise HTTPException(409, str(exc)) from None
    if made is None:
        raise HTTPException(404, "no such character")
    return _out_snap(await _found(request, ctx, number, made))


async def _revert(request: Request, ctx: SessionContext, number: int, snap: int) -> RevertOut:
    _dice_out((await _character(request, ctx, number)).sheet)
    target = await _found(request, ctx, number, snap)
    at = target.created_at
    when = f"{at.day} {at:%b %Y}"
    try:
        saved = await _rpg(request).revert_character(
            ctx, number, snap, label=f"Before going back to “{target.label}” ({when})"
        )
    except SeatedError as exc:
        raise HTTPException(409, str(exc)) from None
    if saved is None:
        raise HTTPException(404, "no such save point")
    return RevertOut(
        character=character_out(await _character(request, ctx, number)), saved_as=saved
    )


async def _delete(request: Request, ctx: SessionContext, number: int, snap: int) -> Response:
    found = await _found(request, ctx, number, snap)
    if not await _rpg(request).delete_snapshot(ctx, number, snap):
        raise HTTPException(404, "no such save point")
    await release_portrait(request, ctx, found.portrait_key)
    return Response(status_code=204)


@router.get("")
async def list_snapshots(
    request: Request, owner: OwnerDep, number: CharacterId
) -> list[SnapshotOut]:
    return await _list(request, _owner(owner), number)


@router.post("", status_code=201)
async def take_snapshot(
    request: Request, owner: OwnerDep, number: CharacterId, body: SnapshotIn
) -> SnapshotOut:
    return await _take(request, _owner(owner), number, body)


@router.get("/{snap}")
async def get_snapshot(
    request: Request, owner: OwnerDep, number: CharacterId, snap: SnapshotId
) -> SnapshotDetailOut:
    return await _detail(request, _owner(owner), number, snap)


@router.post("/{snap}/revert")
async def revert_snapshot(
    request: Request, owner: OwnerDep, number: CharacterId, snap: SnapshotId
) -> RevertOut:
    return await _revert(request, _owner(owner), number, snap)


@router.delete("/{snap}", status_code=204)
async def delete_snapshot(
    request: Request, owner: OwnerDep, number: CharacterId, snap: SnapshotId
) -> Response:
    return await _delete(request, _owner(owner), number, snap)


# ---------- debug ----------


@debug_router.get("")
async def debug_list_snapshots(
    request: Request, _p: DebugDep, number: CharacterId
) -> list[SnapshotOut]:
    request.state.debug_detail = f"rpg character {number} snapshots"
    return await _list(request, _DEBUG_OWNER, number)


@debug_router.post("", status_code=201)
async def debug_take_snapshot(
    request: Request, _p: DebugDep, number: CharacterId, body: SnapshotIn
) -> SnapshotOut:
    request.state.debug_detail = f"rpg character {number} snapshot"
    return await _take(request, _DEBUG_OWNER, number, body)


@debug_router.get("/{snap}")
async def debug_get_snapshot(
    request: Request, _p: DebugDep, number: CharacterId, snap: SnapshotId
) -> SnapshotDetailOut:
    request.state.debug_detail = f"rpg character {number} snapshot {snap}"
    return await _detail(request, _DEBUG_OWNER, number, snap)


@debug_router.post("/{snap}/revert")
async def debug_revert_snapshot(
    request: Request, _p: DebugDep, number: CharacterId, snap: SnapshotId
) -> RevertOut:
    request.state.debug_detail = f"rpg character {number} revert to {snap}"
    return await _revert(request, _DEBUG_OWNER, number, snap)
