"""Traveller character creation (`docs/plans/TRAVELLER_PLAN.md` §4, T2): a roster character
made step by step through the rulebook's lifepath, from a rules pack on the box.

- `router` — the owner (`OwnerDep`), under `/api/rpg/traveller/characters`: start a Traveller,
  read where it stands, take a step, and pick or take back the dice a step was dealt.
  Have the model draft a term's note, an associate, the appearance, or at the end the written
  history, each from the whole life so far; nothing is saved until the owner saves what they
  keep (the history as the character's `history` story field).
- `debug_router` — a debug token, the same under `/api/debug/rpg/traveller/characters`, so a
  creation can be driven and checked from a debug session (owner rule 10).

Dice: `"dice": "mine"` deals the owner hidden boards for the step and runs it on his last pick;
`"engine"` rolls them on the box. A client never sends a face. Responses carry the sheet through
`creation.public`, so the boards that hide his dice never leave the box.
"""

from __future__ import annotations

import copy
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.api.rpg_characters import portrait_url
from jbrain.db.session import SessionContext
from jbrain.llm.errors import LlmError
from jbrain.rpg import snapshots
from jbrain.rpg.engine import RuleError
from jbrain.rpg.intake import STORY_FIELDS
from jbrain.rpg.store import CharacterRow, SqlRpg, StoreError
from jbrain.rpg.traveller import backstory, creation, inventory
from jbrain.rpg.traveller.careers import Rules, rules_from_rules_pack
from jbrain.rpg.traveller.lifepath import Lifepath
from jbrain.rpg.traveller.pack import RulesLibrary, RulesPack

router = APIRouter(prefix="/rpg/traveller/characters", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg/traveller/characters")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
_ID = r"^[a-z][a-z0-9_]{1,39}$"
_ACTION = r"^[a-z_]{2,40}$"
CharacterId = Annotated[int, Path(ge=1, le=2**63 - 1)]
TermNumber = Annotated[int, Path(ge=1, le=99)]
AssociateIndex = Annotated[int, Path(ge=0, le=999)]
# A step's arguments are a handful of names and numbers; the cap keeps a body small.
ARGS_MAX = 12
# The engine's dice and the boards' shuffles: unpredictable, so neither can be foreseen.
_RNG = random.SystemRandom()


class StartIn(BaseModel):
    name: str = Field(min_length=1, max_length=creation.NAME_MAX)
    pack: str = Field(min_length=2, max_length=40, pattern=_ID)


class StepIn(BaseModel):
    action: str = Field(min_length=2, max_length=40, pattern=_ACTION)
    args: dict[str, Any] = Field(default_factory=dict, max_length=ARGS_MAX)
    dice: Literal["mine", "engine"] = "mine"


class PickIn(BaseModel):
    section: int = Field(ge=0, lt=creation.SIDES)


class GearIn(BaseModel):
    """A change to a Traveller's gear between games. `buy` and `sell` deal at the outfitting
    shop at the rules' prices (`item` is the gear's id, or for a sale the name they carry);
    `gain` and `lose` are the owner's own edits, any item by name, with why; `note` sets the
    comment on something they carry (empty clears it)."""

    change: Literal["gain", "lose", "buy", "sell", "note"]
    item: str = Field(min_length=1, max_length=inventory.ITEM_MAX)
    qty: int = Field(default=1, ge=1, le=inventory.QTY_MAX)
    why: str = Field(default="", max_length=inventory.WHY_MAX)
    # The shopping trip's tech level: nothing above it may be bought.
    tl: int | None = Field(default=None, ge=0, le=inventory.TL_MAX)


class HistoryIn(BaseModel):
    text: str = Field(max_length=backstory.HISTORY_MAX)


class AppearanceIn(BaseModel):
    text: str = Field(max_length=STORY_FIELDS["look"])


class PersonalityIn(BaseModel):
    text: str = Field(max_length=backstory.PERSONALITY_MAX)


def _rpg(request: Request) -> SqlRpg:
    found = getattr(request.app.state, "rpg", None)
    if found is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(SqlRpg, found)


def _library(request: Request) -> RulesLibrary:
    found = getattr(request.app.state, "rpg_rules", None)
    if found is None:
        raise HTTPException(503, "The RPG isn't available on this box.")
    return cast(RulesLibrary, found)


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


# Typing a pack's careers is a few milliseconds of work per request otherwise; a pack is
# immutable, so its rules are kept with it until the library replaces it.
_RULES: dict[int, tuple[RulesPack, Rules]] = {}


def _rules(pack: RulesPack) -> Rules:
    held = _RULES.get(id(pack))
    if held is not None and held[0] is pack:
        return held[1]
    try:
        rules = rules_from_rules_pack(pack)
    except RuleError as exc:
        raise HTTPException(409, f"The rules pack can't make characters: {exc}") from None
    _RULES.clear()
    _RULES[id(pack)] = (pack, rules)
    return rules


async def _pack(request: Request, ctx: SessionContext, pack_id: Any) -> RulesPack:
    pack = await _library(request).get(ctx, str(pack_id))
    if pack is None:
        raise HTTPException(409, f"The rules pack {pack_id!r} isn't on this box.")
    return pack


async def _traveller(request: Request, ctx: SessionContext, number: int) -> CharacterRow:
    found = await _rpg(request).character(ctx, number)
    if found is None:
        raise HTTPException(404, "no such character")
    if found.ruleset != "traveller":
        raise HTTPException(409, "That character plays by other rules.")
    return found


def _out(
    number: int,
    sheet: dict[str, Any],
    rules: Rules,
    pack: RulesPack,
    story: dict[str, Any],
    found: CharacterRow | None,
) -> dict[str, Any]:
    try:
        return {
            "id": number,
            **creation.view(sheet, rules, pack),
            # Only an upload sets one (the owner's call): nothing is drawn for a Traveller.
            "portrait_url": portrait_url(found) if found else None,
            "history": story.get("history"),
            "appearance": story.get("look"),
            "personality": story.get("personality"),
            "marks": sheet.get("marks"),
            "inventory": inventory.view(sheet),
        }
    except RuleError as exc:
        raise HTTPException(409, f"This character's lifepath can't be read: {exc}") from None


async def _save(
    request: Request, ctx: SessionContext, number: int, sheet: dict[str, Any], seen: datetime
) -> None:
    """Write the sheet only if nobody has since: two taps at once (a pick and a take-back, two
    picks) would otherwise both see the dice, and the later write would undo the earlier."""
    try:
        saved = await _rpg(request).save_character(ctx, number, sheet=sheet, seen=seen)
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from None
    if not saved:
        raise HTTPException(409, "The character changed meanwhile; read it again.")


async def _start(request: Request, ctx: SessionContext, body: StartIn) -> dict[str, Any]:
    pack = await _library(request).get(ctx, body.pack)
    if pack is None:
        raise HTTPException(422, f"There is no rules pack {body.pack!r} on this box.")
    rules = _rules(pack)
    try:
        sheet = creation.new_sheet(body.name, pack.id, rules)
        number = await _rpg(request).add_character(ctx, sheet=sheet, story={}, ruleset="traveller")
    except (RuleError, StoreError) as exc:
        raise HTTPException(422, str(exc)) from None
    return _out(number, sheet, rules, pack, {}, None)


async def _read(request: Request, ctx: SessionContext, number: int) -> dict[str, Any]:
    found = await _traveller(request, ctx, number)
    pack = await _pack(request, ctx, found.sheet.get("pack"))
    return _out(number, dict(found.sheet), _rules(pack), pack, found.story, found)


async def _change(
    request: Request,
    ctx: SessionContext,
    number: int,
    do: Callable[[dict[str, Any], Rules], dict[str, Any]],
) -> dict[str, Any]:
    """Read, change and save one character. Dice seen by a step the rules then refused stay
    on the sheet (`creation._run`), so a refusal saves whatever changed before it answers."""
    found = await _traveller(request, ctx, number)
    if await _rpg(request).character_seated(ctx, number):
        raise HTTPException(409, "That character is in a game that is still going.")
    pack = await _pack(request, ctx, found.sheet.get("pack"))
    rules = _rules(pack)
    before = copy.deepcopy(dict(found.sheet))
    sheet = copy.deepcopy(before)
    try:
        done = do(sheet, rules)
    except RuleError as exc:
        if sheet != before:
            await _save(request, ctx, number, sheet, found.updated_at)
        raise HTTPException(422, str(exc)) from None
    except Exception:
        if sheet != before:
            await _save(request, ctx, number, sheet, found.updated_at)
        raise
    await _save(request, ctx, number, sheet, found.updated_at)
    return {**_out(number, sheet, rules, pack, found.story, found), **done}


async def _step(request: Request, ctx: SessionContext, number: int, body: StepIn) -> dict[str, Any]:
    own = body.dice == "mine"
    return await _change(
        request,
        ctx,
        number,
        lambda sheet, rules: creation.act(
            sheet, rules, body.action, body.args, own_dice=own, rng=_RNG
        ),
    )


async def _pick(request: Request, ctx: SessionContext, number: int, body: PickIn) -> dict[str, Any]:
    return await _change(
        request, ctx, number, lambda sheet, rules: creation.pick(sheet, rules, body.section)
    )


def _outfittable(sheet: dict[str, Any]) -> bool:
    return (sheet.get("lifepath") or {}).get("step") == "done" and not sheet.get("dead")


async def _gear(request: Request, ctx: SessionContext, number: int, body: GearIn) -> dict[str, Any]:
    found = await _traveller(request, ctx, number)
    pack = await _pack(request, ctx, found.sheet.get("pack"))
    now = datetime.now(UTC)
    if _outfittable(found.sheet) and not await _rpg(request).character_seated(ctx, number):
        await snapshots.before_outfitting(_rpg(request), ctx, number, now=now)

    def do(sheet: dict[str, Any], _rules: Rules) -> dict[str, Any]:
        if not _outfittable(sheet):
            raise RuleError("Only a finished, living Traveller can change their gear.")
        if body.change in ("buy", "sell"):
            entry = inventory.trade(
                sheet, pack, body.change, body.item, body.qty, where="shop", at=now, tl=body.tl
            )
        else:
            entry = inventory.record(
                sheet, body.change, body.item, why=body.why, where="sheet", at=now, qty=body.qty
            )
        return {"entry": entry}

    return await _change(request, ctx, number, do)


def _take_back(sheet: dict[str, Any], _rules: Rules) -> dict[str, Any]:
    creation.cancel(sheet)
    return {}


async def _cancel(request: Request, ctx: SessionContext, number: int) -> dict[str, Any]:
    return await _change(request, ctx, number, _take_back)


def _llm(request: Request) -> backstory.Conversant:
    found = getattr(request.app.state, "llm_router", None)
    if found is None:
        raise HTTPException(503, "No model is available on this box.")
    return cast(backstory.Conversant, found)


DraftOf = Callable[[backstory.Conversant, Lifepath, dict[str, Any], str], Awaitable[str]]


class DraftIn(BaseModel):
    """What the owner has typed so far, for a draft that rewrites it rather than starting
    afresh; empty or absent asks for a draft from the life alone."""

    idea: str = Field(default="", max_length=backstory.HISTORY_MAX)


async def _draft(
    request: Request, ctx: SessionContext, number: int, of: DraftOf, body: DraftIn | None
) -> dict[str, Any]:
    """A draft only: the owner reads it, edits it or asks again, and saves what they keep."""
    found = await _traveller(request, ctx, number)
    pack = await _pack(request, ctx, found.sheet.get("pack"))
    try:
        path = creation.load(found.sheet, _rules(pack))
        text = await of(_llm(request), path, dict(found.story), body.idea if body else "")
    except RuleError as exc:
        raise HTTPException(409, str(exc)) from None
    except LlmError:
        raise HTTPException(503, "The model isn't answering; try again in a moment.") from None
    return {"draft": text}


def _of_history(
    llm: backstory.Conversant, path: Lifepath, _story: dict[str, Any], idea: str
) -> Awaitable[str]:
    return backstory.draft(llm, path, idea)


def _of_look(
    llm: backstory.Conversant, path: Lifepath, story: dict[str, Any], idea: str
) -> Awaitable[str]:
    return backstory.draft_look(llm, path, story.get("history"), idea)


def _of_personality(
    llm: backstory.Conversant, path: Lifepath, story: dict[str, Any], idea: str
) -> Awaitable[str]:
    return backstory.draft_personality(llm, path, story.get("history"), story.get("look"), idea)


def _of_term(term: int) -> DraftOf:
    def of(
        llm: backstory.Conversant, path: Lifepath, story: dict[str, Any], idea: str
    ) -> Awaitable[str]:
        return backstory.draft_term(llm, path, term, story.get("history"), idea)

    return of


def _of_associate(index: int) -> DraftOf:
    def of(
        llm: backstory.Conversant, path: Lifepath, story: dict[str, Any], idea: str
    ) -> Awaitable[str]:
        return backstory.draft_associate(llm, path, index, story.get("history"), idea)

    return of


async def _history(
    request: Request, ctx: SessionContext, number: int, body: HistoryIn
) -> dict[str, Any]:
    return await _locked_field(request, ctx, number, "history", body.text)


async def _personality(
    request: Request, ctx: SessionContext, number: int, body: PersonalityIn
) -> dict[str, Any]:
    return await _locked_field(request, ctx, number, "personality", body.text)


async def _locked_field(
    request: Request, ctx: SessionContext, number: int, field: str, text: str
) -> dict[str, Any]:
    """A story field read every turn (the referee's history, the AI seat's personality): a
    game under way keeps the one it began with."""
    found = await _traveller(request, ctx, number)
    if await _rpg(request).character_seated(ctx, number):
        raise HTTPException(409, "That character is in a game that is still going.")
    pack = await _pack(request, ctx, found.sheet.get("pack"))
    story = dict(found.story)
    words = text.strip()
    if words:
        story[field] = words
    else:
        story.pop(field, None)
    try:
        saved = await _rpg(request).save_character(ctx, number, story=story, seen=found.updated_at)
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from None
    if not saved:
        raise HTTPException(409, "The character changed meanwhile; read it again.")
    return _out(number, dict(found.sheet), _rules(pack), pack, story, found)


async def _appearance(
    request: Request, ctx: SessionContext, number: int, body: AppearanceIn
) -> dict[str, Any]:
    """How the Traveller looks now (the `look` story field). Unlike the history it may change
    mid-game, as a character does (a wound, a disguise, a new coat): a seated game reads it at
    its next run, which the owner's next move starts."""
    found = await _traveller(request, ctx, number)
    pack = await _pack(request, ctx, found.sheet.get("pack"))
    story = dict(found.story)
    words = body.text.strip()
    if words:
        story["look"] = words
    else:
        story.pop("look", None)
    try:
        saved = await _rpg(request).save_character(ctx, number, story=story, seen=found.updated_at)
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from None
    if not saved:
        raise HTTPException(409, "The character changed meanwhile; read it again.")
    return _out(number, dict(found.sheet), _rules(pack), pack, story, found)


# ---------- the owner ----------


@router.post("", status_code=201)
async def start(request: Request, owner: OwnerDep, body: StartIn) -> dict[str, Any]:
    return await _start(request, _owner(owner), body)


@router.get("/{number}")
async def read(request: Request, owner: OwnerDep, number: CharacterId) -> dict[str, Any]:
    return await _read(request, _owner(owner), number)


@router.post("/{number}/step")
async def step(
    request: Request, owner: OwnerDep, number: CharacterId, body: StepIn
) -> dict[str, Any]:
    return await _step(request, _owner(owner), number, body)


@router.post("/{number}/pick")
async def pick(
    request: Request, owner: OwnerDep, number: CharacterId, body: PickIn
) -> dict[str, Any]:
    return await _pick(request, _owner(owner), number, body)


@router.post("/{number}/gear")
async def gear(
    request: Request, owner: OwnerDep, number: CharacterId, body: GearIn
) -> dict[str, Any]:
    return await _gear(request, _owner(owner), number, body)


@router.post("/{number}/cancel")
async def cancel(request: Request, owner: OwnerDep, number: CharacterId) -> dict[str, Any]:
    return await _cancel(request, _owner(owner), number)


@router.post("/{number}/history/draft")
async def draft_history(
    request: Request, owner: OwnerDep, number: CharacterId, body: DraftIn | None = None
) -> dict[str, Any]:
    return await _draft(request, _owner(owner), number, _of_history, body)


@router.post("/{number}/notes/{term}/draft")
async def draft_term_note(
    request: Request,
    owner: OwnerDep,
    number: CharacterId,
    term: TermNumber,
    body: DraftIn | None = None,
) -> dict[str, Any]:
    return await _draft(request, _owner(owner), number, _of_term(term), body)


@router.post("/{number}/appearance/draft")
async def draft_appearance(
    request: Request, owner: OwnerDep, number: CharacterId, body: DraftIn | None = None
) -> dict[str, Any]:
    return await _draft(request, _owner(owner), number, _of_look, body)


@router.post("/{number}/associates/{index}/draft")
async def draft_associate(
    request: Request,
    owner: OwnerDep,
    number: CharacterId,
    index: AssociateIndex,
    body: DraftIn | None = None,
) -> dict[str, Any]:
    return await _draft(request, _owner(owner), number, _of_associate(index), body)


@router.post("/{number}/personality/draft")
async def draft_personality(
    request: Request, owner: OwnerDep, number: CharacterId, body: DraftIn | None = None
) -> dict[str, Any]:
    return await _draft(request, _owner(owner), number, _of_personality, body)


@router.put("/{number}/personality")
async def save_personality(
    request: Request, owner: OwnerDep, number: CharacterId, body: PersonalityIn
) -> dict[str, Any]:
    return await _personality(request, _owner(owner), number, body)


@router.put("/{number}/history")
async def save_history(
    request: Request, owner: OwnerDep, number: CharacterId, body: HistoryIn
) -> dict[str, Any]:
    return await _history(request, _owner(owner), number, body)


@router.put("/{number}/appearance")
async def save_appearance(
    request: Request, owner: OwnerDep, number: CharacterId, body: AppearanceIn
) -> dict[str, Any]:
    return await _appearance(request, _owner(owner), number, body)


# ---------- a debug token ----------


@debug_router.post("", status_code=201)
async def debug_start(request: Request, _p: DebugDep, body: StartIn) -> dict[str, Any]:
    request.state.debug_detail = "rpg traveller start"
    return await _start(request, _DEBUG_OWNER, body)


@debug_router.get("/{number}")
async def debug_read(request: Request, _p: DebugDep, number: CharacterId) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number}"
    return await _read(request, _DEBUG_OWNER, number)


@debug_router.post("/{number}/step")
async def debug_step(
    request: Request, _p: DebugDep, number: CharacterId, body: StepIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} {body.action}"
    return await _step(request, _DEBUG_OWNER, number, body)


@debug_router.post("/{number}/pick")
async def debug_pick(
    request: Request, _p: DebugDep, number: CharacterId, body: PickIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} pick"
    return await _pick(request, _DEBUG_OWNER, number, body)


@debug_router.post("/{number}/gear")
async def debug_gear(
    request: Request, _p: DebugDep, number: CharacterId, body: GearIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} gear"
    return await _gear(request, _DEBUG_OWNER, number, body)


@debug_router.post("/{number}/cancel")
async def debug_cancel(request: Request, _p: DebugDep, number: CharacterId) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} cancel"
    return await _cancel(request, _DEBUG_OWNER, number)


@debug_router.post("/{number}/history/draft")
async def debug_draft_history(
    request: Request, _p: DebugDep, number: CharacterId, body: DraftIn | None = None
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} history draft"
    return await _draft(request, _DEBUG_OWNER, number, _of_history, body)


@debug_router.post("/{number}/notes/{term}/draft")
async def debug_draft_term_note(
    request: Request,
    _p: DebugDep,
    number: CharacterId,
    term: TermNumber,
    body: DraftIn | None = None,
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} term {term} note draft"
    return await _draft(request, _DEBUG_OWNER, number, _of_term(term), body)


@debug_router.post("/{number}/appearance/draft")
async def debug_draft_appearance(
    request: Request, _p: DebugDep, number: CharacterId, body: DraftIn | None = None
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} appearance draft"
    return await _draft(request, _DEBUG_OWNER, number, _of_look, body)


@debug_router.post("/{number}/associates/{index}/draft")
async def debug_draft_associate(
    request: Request,
    _p: DebugDep,
    number: CharacterId,
    index: AssociateIndex,
    body: DraftIn | None = None,
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} associate {index} draft"
    return await _draft(request, _DEBUG_OWNER, number, _of_associate(index), body)


@debug_router.post("/{number}/personality/draft")
async def debug_draft_personality(
    request: Request, _p: DebugDep, number: CharacterId, body: DraftIn | None = None
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} personality draft"
    return await _draft(request, _DEBUG_OWNER, number, _of_personality, body)


@debug_router.put("/{number}/personality")
async def debug_save_personality(
    request: Request, _p: DebugDep, number: CharacterId, body: PersonalityIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} personality"
    return await _personality(request, _DEBUG_OWNER, number, body)


@debug_router.put("/{number}/history")
async def debug_save_history(
    request: Request, _p: DebugDep, number: CharacterId, body: HistoryIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} history"
    return await _history(request, _DEBUG_OWNER, number, body)


@debug_router.put("/{number}/appearance")
async def debug_save_appearance(
    request: Request, _p: DebugDep, number: CharacterId, body: AppearanceIn
) -> dict[str, Any]:
    request.state.debug_detail = f"rpg traveller {number} appearance"
    return await _appearance(request, _DEBUG_OWNER, number, body)
