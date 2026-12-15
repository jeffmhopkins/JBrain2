"""RPG campaign routes (`jbrain.rpg.campaign`, plan §6 and §11 row D).

- `router` — the owner (`OwnerDep`), under `/api/rpg`: settings (built-in and the owner's private
  packs), campaigns (rename, archive, delete) and their stages, plot threads, building the next
  game, downtime between games, advancement, and the recap.
- `debug_router` — a debug token: the same under `/api/debug/rpg`, so a campaign can be set up,
  advanced and read back from a debug session (owner rule 10: no operator feature is
  shell-only), which is also how AI-only campaigns are tuned.

A setting's GM notes, a GM-only thread and the GM's notes are never served: every read here is
what the table knows.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Annotated, Any, Literal, TypeVar, cast

import structlog
from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.db.session import SessionContext
from jbrain.rpg.campaign import (
    CampaignError,
    Campaigns,
    ConflictError,
    GameMaker,
    NotFoundError,
    setting_view,
)
from jbrain.rpg.personas import GM_PERSONA
from jbrain.rpg.setting import MAX_PACK_CHARS
from jbrain.rpg.store import CHAR_LOG_ENTRY_MAX, CHAR_LOG_MAX

log = structlog.get_logger()

router = APIRouter(prefix="/rpg", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")

# Ids past bigint would reach Postgres and fail there as a 500.
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]
LogIndex = Annotated[int, Path(ge=0, lt=CHAR_LOG_MAX)]
SettingId = Annotated[str, Path(min_length=2, max_length=40, pattern=r"^[a-z][a-z0-9_]+$")]


class PackIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_PACK_CHARS)


class CampaignIn(BaseModel):
    setting: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=120)


class CampaignEdit(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    archived: bool | None = None


class EnrolIn(BaseModel):
    character_id: int = Field(ge=1, le=2**63 - 1)


class StageIn(BaseModel):
    stage: Literal["early", "mid", "end"]
    arc: int | None = Field(default=None, ge=1, le=2**63 - 1)


class SeatIn(BaseModel):
    seat: str = Field(min_length=1, max_length=8)
    kind: str = Field(min_length=1, max_length=16)
    persona: str | None = Field(default=None, max_length=64)
    character_id: int | None = Field(default=None, ge=1, le=2**63 - 1)


class GameIn(BaseModel):
    kind: Literal["starter", "mid", "end", "one_off"]
    gm_persona: str = Field(default=GM_PERSONA, min_length=1, max_length=64)
    seats: list[SeatIn] = Field(min_length=1, max_length=4)
    plot: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=120)


class DowntimeIn(BaseModel):
    character_id: int = Field(ge=1, le=2**63 - 1)
    action: Literal["acquire", "project", "recover", "reduce_heat", "train", "vice"]
    track: str | None = Field(default=None, max_length=16)
    # The action rolled for a project or for reducing heat, such as "hack" or "charm".
    action_used: str | None = Field(default=None, max_length=16)
    asset: str | None = Field(default=None, max_length=80)
    cost: int | None = Field(default=None, ge=1, le=1_000_000)
    project: str | None = Field(default=None, max_length=80)
    segments: int | None = None


class AdvanceIn(BaseModel):
    action: str | None = Field(default=None, max_length=16)
    ability: str | None = Field(default=None, max_length=80)


class LogIn(BaseModel):
    text: str = Field(min_length=1, max_length=CHAR_LOG_ENTRY_MAX)


class LogEdit(BaseModel):
    # The entry's text as the screen showed it, so an edit never lands on a line a seat added
    # meanwhile. A null or blank `text` deletes the entry.
    was: str = Field(max_length=CHAR_LOG_ENTRY_MAX)
    text: str | None = Field(default=None, max_length=CHAR_LOG_ENTRY_MAX)


class GameOut(BaseModel):
    game_id: int


def _campaigns(request: Request) -> Campaigns:
    found = getattr(request.app.state, "rpg_campaigns", None)
    if found is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(Campaigns, found)


def _maker(request: Request) -> GameMaker:
    found = getattr(request.app.state, "rpg_runner", None)
    if found is None:
        raise HTTPException(503, "Games can't be started on this box yet.")
    return cast(GameMaker, found)


_T = TypeVar("_T")


async def _call(work: Awaitable[_T]) -> _T:
    try:
        return await work
    except NotFoundError as exc:
        raise HTTPException(404, str(exc)) from None
    except ConflictError as exc:
        raise HTTPException(409, str(exc)) from None
    except CampaignError as exc:
        raise HTTPException(422, str(exc)) from None


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


# ---------- handlers, shared by the owner and the debug routes ----------


async def _settings(request: Request, ctx: SessionContext) -> list[dict[str, Any]]:
    found = await _campaigns(request).library.all(ctx)
    return [setting_view(s) for s in found.values()]


async def _add_pack(request: Request, ctx: SessionContext, body: PackIn) -> dict[str, Any]:
    setting = await _call(_campaigns(request).library.add_private(ctx, body.text))
    # A pack's art is painted on the box when it loads (RPG_PACK_ART_PLAN.md A2), in the
    # background; a game's first turn tries again whatever this could not start.
    painter = getattr(request.app.state, "rpg_pictures", None)
    if painter is not None:
        try:
            await painter.load_art(ctx, setting)
        except Exception:  # noqa: BLE001 — the pack is loaded; its art waits for a game
            log.warning("rpg.pack_art_load_failed", setting=setting.id, exc_info=True)
    return setting_view(setting)


async def _remove_pack(request: Request, ctx: SessionContext, setting_id: str) -> None:
    svc = _campaigns(request)
    if any(c["setting"] == setting_id for c in await svc.campaigns(ctx)):
        raise HTTPException(409, "A campaign is played in that setting; delete it first.")
    if not await svc.library.remove_private(ctx, setting_id):
        raise HTTPException(404, "There is no private setting by that id.")
    # Its art goes with it: the book's pictures are not kept for a pack the box no longer has.
    painter = getattr(request.app.state, "rpg_pictures", None)
    if painter is not None:
        try:
            await painter.drop_art(ctx, setting_id)
        except Exception:  # noqa: BLE001 — the pack is removed; its rows outlive it harmlessly
            log.warning("rpg.pack_art_drop_failed", setting=setting_id, exc_info=True)


async def _create(request: Request, ctx: SessionContext, body: CampaignIn) -> dict[str, Any]:
    svc = _campaigns(request)
    number = await _call(svc.create(ctx, setting_id=body.setting, title=body.title))
    return await _call(svc.summary(ctx, number))


async def _game(request: Request, ctx: SessionContext, number: int, body: GameIn) -> GameOut:
    svc, maker = _campaigns(request), _maker(request)
    game_id = await _call(
        svc.build_game(
            ctx,
            maker,
            number,
            kind=body.kind,
            gm_persona=body.gm_persona,
            seats=[s.model_dump(exclude_none=True) for s in body.seats],
            plot=body.plot,
            title=body.title,
        )
    )
    return GameOut(game_id=game_id)


async def _downtime(
    request: Request, ctx: SessionContext, number: int, body: DowntimeIn
) -> dict[str, Any]:
    opts = body.model_dump(exclude={"character_id", "action"}, exclude_none=True)
    return await _call(
        _campaigns(request).downtime(ctx, number, body.character_id, body.action, opts)
    )


async def _advance(
    request: Request, ctx: SessionContext, number: int, body: AdvanceIn
) -> dict[str, Any]:
    return await _call(
        _campaigns(request).advance(ctx, number, action=body.action, ability=body.ability)
    )


# ---------- the owner ----------


@router.get("/settings")
async def list_settings(request: Request, owner: OwnerDep) -> list[dict[str, Any]]:
    return await _settings(request, _owner(owner))


@router.post("/settings", status_code=201)
async def add_setting(request: Request, owner: OwnerDep, body: PackIn) -> dict[str, Any]:
    return await _add_pack(request, _owner(owner), body)


@router.delete("/settings/{setting_id}", status_code=204)
async def remove_setting(request: Request, owner: OwnerDep, setting_id: SettingId) -> None:
    await _remove_pack(request, _owner(owner), setting_id)


@router.get("/campaigns")
async def list_campaigns(request: Request, owner: OwnerDep) -> list[dict[str, Any]]:
    return await _campaigns(request).campaigns(_owner(owner))


@router.post("/campaigns", status_code=201)
async def create_campaign(request: Request, owner: OwnerDep, body: CampaignIn) -> dict[str, Any]:
    return await _create(request, _owner(owner), body)


@router.get("/campaigns/{number}")
async def get_campaign(request: Request, owner: OwnerDep, number: Id) -> dict[str, Any]:
    return await _call(_campaigns(request).summary(_owner(owner), number))


@router.patch("/campaigns/{number}")
async def edit_campaign(
    request: Request, owner: OwnerDep, number: Id, body: CampaignEdit
) -> dict[str, Any]:
    svc = _campaigns(request)
    await _call(svc.edit(_owner(owner), number, title=body.title, archived=body.archived))
    return await _call(svc.summary(_owner(owner), number))


@router.delete("/campaigns/{number}", status_code=204)
async def delete_campaign(request: Request, owner: OwnerDep, number: Id) -> None:
    await _call(_campaigns(request).delete(_owner(owner), number))


@router.post("/campaigns/{number}/enrol", status_code=204)
async def enrol(request: Request, owner: OwnerDep, number: Id, body: EnrolIn) -> None:
    await _call(_campaigns(request).enrol(_owner(owner), number, body.character_id))


@router.post("/campaigns/{number}/stage", status_code=204)
async def move_stage(request: Request, owner: OwnerDep, number: Id, body: StageIn) -> None:
    await _call(_campaigns(request).move_stage(_owner(owner), number, body.stage, arc=body.arc))


@router.post("/campaigns/{number}/threads/{note}/choose", status_code=204)
async def choose_thread(request: Request, owner: OwnerDep, number: Id, note: Id) -> None:
    await _call(_campaigns(request).choose_thread(_owner(owner), number, note))


@router.post("/campaigns/{number}/games", status_code=201)
async def build_game(request: Request, owner: OwnerDep, number: Id, body: GameIn) -> GameOut:
    return await _game(request, _owner(owner), number, body)


@router.get("/campaigns/{number}/recap")
async def recap(request: Request, owner: OwnerDep, number: Id) -> dict[str, Any]:
    return await _call(_campaigns(request).recap(_owner(owner), number))


@router.post("/campaigns/{number}/downtime")
async def downtime(
    request: Request, owner: OwnerDep, number: Id, body: DowntimeIn
) -> dict[str, Any]:
    return await _downtime(request, _owner(owner), number, body)


@router.post("/characters/{number}/advance")
async def advance(request: Request, owner: OwnerDep, number: Id, body: AdvanceIn) -> dict[str, Any]:
    return await _advance(request, _owner(owner), number, body)


@router.get("/campaigns/{number}/characters/{character}/log")
async def character_log(
    request: Request, owner: OwnerDep, number: Id, character: Id
) -> list[dict[str, Any]]:
    return await _call(_campaigns(request).character_log(_owner(owner), number, character))


@router.post("/campaigns/{number}/characters/{character}/log")
async def add_character_log(
    request: Request, owner: OwnerDep, number: Id, character: Id, body: LogIn
) -> list[dict[str, Any]]:
    return await _call(
        _campaigns(request).add_character_log(_owner(owner), number, character, body.text)
    )


@router.patch("/campaigns/{number}/characters/{character}/log/{index}")
async def edit_character_log(
    request: Request, owner: OwnerDep, number: Id, character: Id, index: LogIndex, body: LogEdit
) -> list[dict[str, Any]]:
    return await _call(
        _campaigns(request).edit_character_log(
            _owner(owner), number, character, index, was=body.was, text=body.text
        )
    )


# ---------- a debug token ----------


@debug_router.get("/settings")
async def debug_list_settings(request: Request, _p: DebugDep) -> list[dict[str, Any]]:
    request.state.debug_detail = "rpg settings"
    return await _settings(request, _DEBUG_OWNER)


@debug_router.post("/settings", status_code=201)
async def debug_add_setting(request: Request, _p: DebugDep, body: PackIn) -> dict[str, Any]:
    request.state.debug_detail = "rpg setting add"
    return await _add_pack(request, _DEBUG_OWNER, body)


@debug_router.delete("/settings/{setting_id}", status_code=204)
async def debug_remove_setting(request: Request, _p: DebugDep, setting_id: SettingId) -> None:
    request.state.debug_detail = f"rpg setting remove {setting_id}"
    await _remove_pack(request, _DEBUG_OWNER, setting_id)


@debug_router.get("/campaigns")
async def debug_list_campaigns(request: Request, _p: DebugDep) -> list[dict[str, Any]]:
    request.state.debug_detail = "rpg campaigns"
    return await _campaigns(request).campaigns(_DEBUG_OWNER)


@debug_router.post("/campaigns", status_code=201)
async def debug_create_campaign(request: Request, _p: DebugDep, body: CampaignIn) -> dict[str, Any]:
    request.state.debug_detail = "rpg campaign create"
    return await _create(request, _DEBUG_OWNER, body)


@debug_router.get("/campaigns/{number}")
async def debug_get_campaign(request: Request, _p: DebugDep, number: Id) -> dict[str, Any]:
    request.state.debug_detail = f"rpg campaign {number}"
    return await _call(_campaigns(request).summary(_DEBUG_OWNER, number))


@debug_router.patch("/campaigns/{number}")
async def debug_edit_campaign(
    request: Request, _p: DebugDep, number: Id, body: CampaignEdit
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg campaign {number} edit"
    svc = _campaigns(request)
    await _call(svc.edit(_DEBUG_OWNER, number, title=body.title, archived=body.archived))
    return await _call(svc.summary(_DEBUG_OWNER, number))


@debug_router.delete("/campaigns/{number}", status_code=204)
async def debug_delete_campaign(request: Request, _p: DebugDep, number: Id) -> None:
    request.state.debug_detail = f"rpg campaign {number} delete"
    await _call(_campaigns(request).delete(_DEBUG_OWNER, number))


@debug_router.post("/campaigns/{number}/enrol", status_code=204)
async def debug_enrol(request: Request, _p: DebugDep, number: Id, body: EnrolIn) -> None:
    request.state.debug_detail = f"rpg campaign {number} enroll"
    await _call(_campaigns(request).enrol(_DEBUG_OWNER, number, body.character_id))


@debug_router.post("/campaigns/{number}/stage", status_code=204)
async def debug_move_stage(request: Request, _p: DebugDep, number: Id, body: StageIn) -> None:
    request.state.debug_detail = f"rpg campaign {number} stage {body.stage}"
    await _call(_campaigns(request).move_stage(_DEBUG_OWNER, number, body.stage, arc=body.arc))


@debug_router.post("/campaigns/{number}/threads/{note}/choose", status_code=204)
async def debug_choose_thread(request: Request, _p: DebugDep, number: Id, note: Id) -> None:
    request.state.debug_detail = f"rpg campaign {number} thread {note}"
    await _call(_campaigns(request).choose_thread(_DEBUG_OWNER, number, note))


@debug_router.post("/campaigns/{number}/games", status_code=201)
async def debug_build_game(request: Request, _p: DebugDep, number: Id, body: GameIn) -> GameOut:
    request.state.debug_detail = f"rpg campaign {number} game {body.kind}"
    return await _game(request, _DEBUG_OWNER, number, body)


@debug_router.get("/campaigns/{number}/recap")
async def debug_recap(request: Request, _p: DebugDep, number: Id) -> dict[str, Any]:
    request.state.debug_detail = f"rpg campaign {number} recap"
    return await _call(_campaigns(request).recap(_DEBUG_OWNER, number))


@debug_router.post("/campaigns/{number}/downtime")
async def debug_downtime(
    request: Request, _p: DebugDep, number: Id, body: DowntimeIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg campaign {number} downtime {body.action}"
    return await _downtime(request, _DEBUG_OWNER, number, body)


@debug_router.post("/characters/{number}/advance")
async def debug_advance(
    request: Request, _p: DebugDep, number: Id, body: AdvanceIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg character {number} advance"
    return await _advance(request, _DEBUG_OWNER, number, body)


@debug_router.get("/campaigns/{number}/characters/{character}/log")
async def debug_character_log(
    request: Request, _p: DebugDep, number: Id, character: Id
) -> list[dict[str, Any]]:
    request.state.debug_detail = f"rpg campaign {number} character {character} log"
    return await _call(_campaigns(request).character_log(_DEBUG_OWNER, number, character))


@debug_router.post("/campaigns/{number}/characters/{character}/log")
async def debug_add_character_log(
    request: Request, _p: DebugDep, number: Id, character: Id, body: LogIn
) -> list[dict[str, Any]]:
    request.state.debug_detail = f"rpg campaign {number} character {character} log add"
    return await _call(
        _campaigns(request).add_character_log(_DEBUG_OWNER, number, character, body.text)
    )


@debug_router.patch("/campaigns/{number}/characters/{character}/log/{index}")
async def debug_edit_character_log(
    request: Request, _p: DebugDep, number: Id, character: Id, index: LogIndex, body: LogEdit
) -> list[dict[str, Any]]:
    request.state.debug_detail = f"rpg campaign {number} character {character} log edit {index}"
    return await _call(
        _campaigns(request).edit_character_log(
            _DEBUG_OWNER, number, character, index, was=body.was, text=body.text
        )
    )
