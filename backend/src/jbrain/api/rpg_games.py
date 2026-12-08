"""The RPG's game routes (`docs/plans/SCIFI_RPG_PLAN.md` §11): owner-only, under `/api/rpg`.

- `router`: the owner (`OwnerDep`) lists personas, creates, reads and streams games, starts,
  pauses and resumes them, makes his seat's moves and dice picks, takes or hands a seat, ends
  and deletes a game.
- `debug_router`: a debug token, the same under `/api/debug/rpg`, plus `POST /games/{id}/run`,
  which plays an all-persona game headless (owner rule 10: tuning needs no terminal).

An owner roll's hidden boards are never in any response but the one tap that reveals a board.
A move that answers a decision the game is no longer waiting on is a 409.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, Literal, TypeVar, cast

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.db.session import SessionContext
from jbrain.rpg.engine import RuleError
from jbrain.rpg.runner import GameError, NotFoundError, RpgRunner, personas
from jbrain.rpg.store import GameRow, SqlRpg, StoreError
from jbrain.rpg.table import StalePendingError, TableError

router = APIRouter(prefix="/rpg", tags=["rpg"])
debug_router = APIRouter(prefix="/debug/rpg")

_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
_KEEPALIVE = 15.0
# A stream ends after this long and the client reconnects with `?after=`, so a stream opened
# with a debug token never outlives the token for long.
_STREAM_SECONDS = 30 * 60
T = TypeVar("T")
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]
Seat = Annotated[str, Path(pattern=r"^s[1-4]$")]


class PersonaOut(BaseModel):
    name: str
    label: str


class SeatIn(BaseModel):
    seat: str = Field(max_length=4)
    kind: str = Field(max_length=16)
    persona: str | None = Field(default=None, max_length=64)
    character_id: int | None = Field(default=None, ge=1, le=2**63 - 1)


class CreateIn(BaseModel):
    campaign_id: int = Field(ge=1, le=2**63 - 1)
    kind: str = Field(max_length=16)
    title: str = Field(min_length=1, max_length=200)
    gm_persona: str = Field(default="jerv", max_length=64)
    seats: list[SeatIn] = Field(max_length=5)


class CreatedOut(BaseModel):
    id: int


class GameOut(BaseModel):
    id: int
    campaign_id: int
    kind: str
    title: str
    status: str
    sessions: int
    state: dict[str, Any]
    updated_at: datetime


class GameDetailOut(GameOut):
    transcript: list[dict[str, Any]]
    # The index of the first entry in `transcript` (non-zero with `?after=`).
    offset: int = 0


class StatusOut(BaseModel):
    status: str


class MoveIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=4000)


class ChooseIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    push: bool = False
    bargain: bool = False
    trade: Literal["effect", "position"] | None = None
    help: str | None = Field(default=None, pattern=r"^s[1-4]$")
    resist: bool | None = None


class ChosenOut(BaseModel):
    # rolled: the engine rolled; pick: tap the boards; help: a helper answers first;
    # applied: the consequence landed unresisted.
    result: str


class PickIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    section: int = Field(ge=0, le=99)


class AskIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class AskOut(BaseModel):
    answer: str


class HelpIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    help: bool


class HandIn(BaseModel):
    persona: str = Field(max_length=64)


class EndIn(BaseModel):
    summary: str = Field(default="", max_length=4000)


def _runner(request: Request) -> RpgRunner:
    runner = getattr(request.app.state, "rpg_runner", None)
    if runner is None:
        raise HTTPException(503, "The game isn't available on this box.")
    return cast(RpgRunner, runner)


def _store(request: Request) -> SqlRpg:
    store = getattr(request.app.state, "rpg", None)
    if store is None:
        raise HTTPException(503, "The game isn't available on this box.")
    return cast(SqlRpg, store)


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _out(g: GameRow) -> GameOut:
    return GameOut(
        id=g.id,
        campaign_id=g.campaign_id,
        kind=g.kind,
        title=g.title,
        status=g.status,
        sessions=g.sessions,
        state=g.state,
        updated_at=g.updated_at,
    )


async def _guard(work: Awaitable[T]) -> T:
    """The game's refusals as HTTP: a stale decision 409, a refused move 422, none 404."""
    try:
        return await work
    except StalePendingError as exc:
        raise HTTPException(409, str(exc)) from None
    except NotFoundError as exc:
        raise HTTPException(404, str(exc)) from None
    except (GameError, TableError, RuleError, StoreError) as exc:
        raise HTTPException(422, str(exc)) from None


async def _list(request: Request, ctx: SessionContext, campaign_id: int | None) -> list[GameOut]:
    store = _store(request)
    rows = (
        await store.games(ctx, campaign_id)
        if campaign_id is not None
        else await store.all_games(ctx)
    )
    return [_out(g) for g in rows]


def _from(after: int | None) -> int:
    return 0 if after is None else after + 1


async def _one(
    request: Request, ctx: SessionContext, game: int, after: int | None
) -> GameDetailOut:
    row = await _store(request).game(ctx, game)
    if row is None:
        raise HTTPException(404, "There is no such game.")
    start = _from(after)
    transcript = row.transcript or []
    return GameDetailOut(**_out(row).model_dump(), transcript=transcript[start:], offset=start)


async def _create(request: Request, ctx: SessionContext, body: CreateIn) -> CreatedOut:
    number = await _guard(
        _runner(request).create_game(
            ctx,
            body.campaign_id,
            kind=body.kind,
            title=body.title,
            gm_persona=body.gm_persona,
            seats=[s.model_dump(exclude_none=True) for s in body.seats],
        )
    )
    return CreatedOut(id=number)


async def _stream(
    request: Request, ctx: SessionContext, game: int, after: int | None
) -> StreamingResponse:
    runner, store = _runner(request), _store(request)

    async def events(row: GameRow) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _STREAM_SECONDS
        # Registered here, inside the generator, so a response never iterated never holds one
        # of the game's stream places.
        queue = runner.watch(game)
        if queue is None:
            yield b'data: {"error": "too many streams"}\n\n'
            return
        try:
            sent = start = _from(after)
            for i, entry in enumerate((row.transcript or [])[start:], start=start):
                yield _sse({"index": i, "entry": entry})
                sent = i + 1
            yield _sse({"state": row.state, "status": row.status})
            while loop.time() < deadline and not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), _KEEPALIVE)
                except TimeoutError:
                    yield b": keepalive\n\n"
                    continue
                # An entry the opening read already sent is not sent twice.
                if "index" in event and event["index"] < sent:
                    continue
                if "index" in event:
                    sent = event["index"] + 1
                yield _sse(event)
        finally:
            runner.unwatch(game, queue)

    row = await store.game(ctx, game)
    if row is None:
        raise HTTPException(404, "There is no such game.")
    if not runner.can_watch(game):
        raise HTTPException(429, "This game already has as many streams open as it allows.")
    return StreamingResponse(
        events(row),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _sse(event: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n".encode()


# The index of the last entry the client holds: a read or stream with it starts one past it.
After = Annotated[int | None, Query(ge=-1, le=1_000_000)]
CampaignFilter = Annotated[int | None, Query(ge=1, le=2**63 - 1)]


def _owner_ctx(owner: OwnerDep) -> SessionContext:
    return _owner(owner)


def _debug_ctx(_p: DebugDep) -> SessionContext:
    return _DEBUG_OWNER


def _routes(r: APIRouter, who: Callable[..., SessionContext], debug: bool) -> None:
    """The same routes for the owner and for a debug token, differing only in whose context
    they run under and in the debug log's line. Annotations are evaluated here, at definition
    (this module does not postpone them), so each route binds this router's `who`."""

    def note(request: Request, text: str) -> None:
        if debug:
            request.state.debug_detail = f"rpg {text}"

    @r.get("/personas")
    async def list_personas(
        request: Request, _ctx: Annotated[SessionContext, Depends(who)]
    ) -> list[PersonaOut]:
        note(request, "personas")
        return [PersonaOut(**p) for p in personas()]

    @r.get("/games")
    async def list_games(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        campaign_id: CampaignFilter = None,
    ) -> list[GameOut]:
        note(request, "list")
        return await _list(request, ctx, campaign_id)

    @r.post("/games", status_code=201)
    async def create_game(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], body: CreateIn
    ) -> CreatedOut:
        note(request, f"create in campaign {body.campaign_id}")
        return await _create(request, ctx, body)

    @r.get("/games/{game}")
    async def get_game(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        game: Id,
        after: After = None,
    ) -> GameDetailOut:
        note(request, f"read {game}")
        return await _one(request, ctx, game, after)

    @r.get("/games/{game}/stream")
    async def stream_game(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        game: Id,
        after: After = None,
    ) -> StreamingResponse:
        note(request, f"stream {game}")
        return await _stream(request, ctx, game, after)

    @r.post("/games/{game}/start", status_code=202)
    async def start_game(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id
    ) -> StatusOut:
        note(request, f"start {game}")
        return StatusOut(status=await _guard(_runner(request).start(ctx, game)))

    @r.post("/games/{game}/resume", status_code=202)
    async def resume_game(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id
    ) -> StatusOut:
        note(request, f"resume {game}")
        return StatusOut(status=await _guard(_runner(request).resume(ctx, game)))

    @r.post("/games/{game}/pause")
    async def pause_game(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id
    ) -> StatusOut:
        note(request, f"pause {game}")
        return StatusOut(status=await _guard(_runner(request).pause(ctx, game)))

    @r.post("/games/{game}/move", status_code=202)
    async def move(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: MoveIn
    ) -> StatusOut:
        note(request, f"move {game}")
        await _guard(_runner(request).move(ctx, game, body.pending_id, body.text))
        return StatusOut(status="accepted")

    @r.post("/games/{game}/roll/choose")
    async def choose(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: ChooseIn
    ) -> ChosenOut:
        note(request, f"choose {game}")
        got = await _guard(
            _runner(request).choose(
                ctx,
                game,
                body.pending_id,
                push=body.push,
                bargain=body.bargain,
                trade=body.trade,
                help_from=body.help,
                resist=body.resist,
            )
        )
        return ChosenOut(result=got)

    @r.post("/games/{game}/roll/pick")
    async def pick(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: PickIn
    ) -> dict[str, Any]:
        note(request, f"pick {game}")
        return await _guard(_runner(request).pick(ctx, game, body.pending_id, body.section))

    @r.post("/games/{game}/help")
    async def help_(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: HelpIn
    ) -> ChosenOut:
        note(request, f"help {game}")
        got = await _guard(_runner(request).help(ctx, game, body.pending_id, body.help))
        return ChosenOut(result=got)

    @r.post("/games/{game}/ask")
    async def ask(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, body: AskIn
    ) -> AskOut:
        note(request, f"ask {game}")
        return AskOut(answer=await _guard(_runner(request).ask(ctx, game, body.text)))

    @r.post("/games/{game}/end")
    async def end_game(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        game: Id,
        body: EndIn | None = None,
    ) -> StatusOut:
        note(request, f"end {game}")
        await _guard(_runner(request).end(ctx, game, body.summary if body else ""))
        return StatusOut(status="done")

    @r.post("/games/{game}/seats/{seat}/take")
    async def take_seat(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id, seat: Seat
    ) -> StatusOut:
        note(request, f"take {game} {seat}")
        await _guard(_runner(request).take(ctx, game, seat))
        return StatusOut(status="taken")

    @r.post("/games/{game}/seats/{seat}/hand")
    async def hand_seat(
        request: Request,
        ctx: Annotated[SessionContext, Depends(who)],
        game: Id,
        seat: Seat,
        body: HandIn,
    ) -> StatusOut:
        note(request, f"hand {game} {seat}")
        await _guard(_runner(request).hand(ctx, game, seat, body.persona))
        return StatusOut(status="handed")

    @r.delete("/games/{game}", status_code=204)
    async def delete_game(
        request: Request, ctx: Annotated[SessionContext, Depends(who)], game: Id
    ) -> None:
        note(request, f"delete {game}")
        if not await _runner(request).delete(ctx, game):
            raise HTTPException(404, "There is no such game.")


_routes(router, _owner_ctx, debug=False)
_routes(debug_router, _debug_ctx, debug=True)


@debug_router.post("/games/{game}/run", status_code=202)
async def debug_run(request: Request, _p: DebugDep, game: Id) -> StatusOut:
    """Play an all-persona game headless, for tuning the prompts from a debug session."""
    request.state.debug_detail = f"rpg run {game}"
    row = await _store(request).game(_DEBUG_OWNER, game)
    if row is None:
        raise HTTPException(404, "There is no such game.")
    if any(s.get("kind") == "owner" for s in row.state.get("seats", [])):
        raise HTTPException(422, "A headless run needs every filled seat played by a persona.")
    return StatusOut(status=await _guard(_runner(request).start(_DEBUG_OWNER, game)))
