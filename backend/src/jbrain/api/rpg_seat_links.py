"""Seat share links (`docs/plans/SCIFI_RPG_PLAN.md` §3b, wave R5): the owner's mint, list and
revoke, and the guest's public seat routes.

- `router` (owner, under `/api/rpg`): mint a link for one crew seat (the token is in that one
  response and nowhere else), list a game's links, revoke one.
- `public_router` (`/api/rpg-seat`): NO owner dependency. The token travels in the URL
  fragment and is sent in the `X-Seat-Token` header, never in a path or query, so it lands in
  no access log and no `Referer`. Every route is rate-limited per address before the token is
  even hashed, then per link; every answer for a link that is not live is the same 401, so an
  expired, revoked, suspended or ended link cannot be told from an unknown one. The one
  exception is the guest's own ending: for a day after its game ended, the link still reads
  (the view and the stream, so the page can show how it ended), and every act is still 401.

The guest's context reads its own link and inserts its own moves, nothing more (migration
0285). The game it sees is read owner-side and narrowed by `seat_links.guest_view`; a move is
claimed owner-side, which takes the game and seat from the link row, and applied by the
runner exactly as the owner's own move is, under the game's lock and only while that link is
still the seat's live one. A hidden roll's untapped boards never leave: a guest's pick answers
the face it tapped and that one board's faces, as the owner's does, and nothing of the next.
"""

from __future__ import annotations

import asyncio
import json
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypeVar, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from jbrain.api.client_ip import client_ip
from jbrain.api.deps import OwnerDep
from jbrain.api.rpg_characters import _serve as serve_portrait
from jbrain.db.session import SessionContext
from jbrain.locations.ratelimit import TokenBucket
from jbrain.queue import SYSTEM_CTX
from jbrain.rpg.engine import RuleError
from jbrain.rpg.runner import GameError, NotFoundError, RpgRunner
from jbrain.rpg.seat_links import (
    BUDGET_MAX,
    HOURS_MAX,
    LinkDeadError,
    MoveGoneError,
    OutOfTurnsError,
    SeatBusyError,
    SeatLink,
    SeatMove,
    SqlSeatLinks,
    guest_entry,
    guest_view,
    portrait_url,
    seated_characters,
    token_hash,
)
from jbrain.rpg.store import GameRow, SqlRpg, StoreError
from jbrain.rpg.table import StalePendingError, TableError

router = APIRouter(prefix="/rpg", tags=["rpg"])
public_router = APIRouter(prefix="/rpg-seat", tags=["rpg-seat"])

T = TypeVar("T")
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]
Seat = Annotated[str, Path(pattern=r"^s[1-4]$")]
After = Annotated[int | None, Query(ge=-1, le=1_000_000)]
TEXT_MAX = 2000
TOKEN_MAX = 128
_DEAD = "This seat link is not live."
_SPENT = "This seat has used all its turns."
_KEEPALIVE = 15.0
_STREAM_SECONDS = 30 * 60
# A guest's streams on one link, and the game's places guests leave free, so guests can never
# take every one of the owner's.
GUEST_STREAMS = 2
OWNER_STREAMS = 2
_CLOSE: dict[str, Any] = {"_close": True}


# ---------- shapes ----------


class MintIn(BaseModel):
    hours: int = Field(default=24, ge=1, le=HOURS_MAX)
    turn_budget: int = Field(default=40, ge=1, le=BUDGET_MAX)


class MintOut(BaseModel):
    link_id: str
    token: str
    expires_at: datetime
    seat: str
    turn_budget: int


class LinkOut(BaseModel):
    link_id: str
    seat: str
    expires_at: datetime
    turns_used: int
    turn_budget: int
    status: str
    created_at: datetime


class StatusOut(BaseModel):
    status: str


class ResultOut(BaseModel):
    result: str


class GuestMoveIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=TEXT_MAX)


class GuestChooseIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    push: bool = False
    bargain: bool = False
    trade: Literal["effect", "position"] | None = None
    help: str | None = Field(default=None, pattern=r"^s[1-4]$")
    resist: bool | None = None


class GuestPickIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    section: int = Field(ge=0, le=99)


class GuestHelpIn(BaseModel):
    pending_id: str = Field(min_length=1, max_length=64)
    help: bool


# ---------- app state ----------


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


def _links(request: Request) -> SqlSeatLinks:
    links = getattr(request.app.state, "rpg_seat_links", None)
    if links is None:
        raise HTTPException(503, "The game isn't available on this box.")
    return cast(SqlSeatLinks, links)


def _streams(app: Any) -> dict[str, set[asyncio.Queue[dict[str, Any]]]]:
    streams = getattr(app.state, "rpg_seat_streams", None)
    if streams is None:
        streams = {}
        app.state.rpg_seat_streams = streams
    return cast("dict[str, set[asyncio.Queue[dict[str, Any]]]]", streams)


def close_streams(app: Any, link_ids: list[str]) -> None:
    """End a link's open streams now, not at their next liveness check."""
    for link_id in link_ids:
        for queue in list(_streams(app).get(link_id, ())):
            # A full queue is a stream that will re-check the link on its next read anyway.
            if not queue.full():
                queue.put_nowait(_CLOSE)


async def suspend_seat(request: Request, ctx: SessionContext, game: int, seat: str) -> None:
    """The owner took the seat or handed it on: its link stops working (rpg_games' take and
    hand call this). A box without seat links has nothing to suspend."""
    links = getattr(request.app.state, "rpg_seat_links", None)
    if links is None:
        return
    close_streams(request.app, await cast(SqlSeatLinks, links).suspend(ctx, game, seat))


def _now() -> datetime:
    return datetime.now(UTC)


# The game's own refusals, raised before it changes anything: a move refused with one of these
# gives its turn back. Anything else (a store error included) cannot promise that.
_REFUSALS = (TableError, GameError, RuleError, NotFoundError, LinkDeadError)


async def _guard(work: Awaitable[T]) -> T:
    try:
        return await work
    except StalePendingError as exc:
        raise HTTPException(409, str(exc)) from None
    except NotFoundError as exc:
        raise HTTPException(404, str(exc)) from None
    except (GameError, TableError, RuleError, StoreError) as exc:
        raise HTTPException(422, str(exc)) from None


# ---------- the owner's routes ----------


def _owner(owner: Any) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


def _link_out(link: SeatLink, now: datetime) -> LinkOut:
    return LinkOut(
        link_id=link.id,
        seat=link.seat,
        expires_at=link.expires_at,
        turns_used=link.turns_used,
        turn_budget=link.turn_budget,
        status=link.shown_status(now),
        created_at=link.created_at,
    )


@router.post("/games/{game}/seats/{seat}/link", status_code=201)
async def mint_link(
    request: Request,
    response: Response,
    owner: OwnerDep,
    game: Id,
    seat: Seat,
    body: MintIn | None = None,
) -> MintOut:
    """A link for one crew seat that holds a character. The seat is a guest's from now on;
    the token is in this response only."""
    body = body or MintIn()
    ctx = _owner(owner)
    links = _links(request)
    # The runner checks the seat holds a character and is not mid-pick, and makes it a guest's.
    await _guard(_runner(request).seat_guest(ctx, game, seat))
    before = [lk.id for lk in await links.links(ctx, game) if lk.seat == seat]
    token, link = await links.mint(ctx, game, seat, hours=body.hours, turn_budget=body.turn_budget)
    close_streams(request.app, before)
    response.headers["Cache-Control"] = "no-store"
    return MintOut(
        link_id=link.id,
        token=token,
        expires_at=link.expires_at,
        seat=link.seat,
        turn_budget=link.turn_budget,
    )


@router.get("/games/{game}/links")
async def list_links(request: Request, owner: OwnerDep, game: Id) -> list[LinkOut]:
    now = _now()
    return [_link_out(lk, now) for lk in await _links(request).links(_owner(owner), game)]


@router.delete("/links/{link_id}", status_code=204)
async def revoke_link(
    request: Request, owner: OwnerDep, link_id: Annotated[str, Path(max_length=64)]
) -> None:
    """Revoke a link: its seat goes back to the owner and its open streams close."""
    ctx = _owner(owner)
    got = await _links(request).revoke(ctx, link_id)
    if got is None:
        raise HTTPException(404, "There is no such link.")
    link, was_in_force = got
    close_streams(request.app, [link.id])
    if was_in_force:
        await _guard(_runner(request).unseat_guest(ctx, link.game_id, link.seat))


# ---------- the guest ----------


@dataclass(frozen=True)
class Guest:
    token_sha256: str
    link: SeatLink


def _limit(request: Request, name: str, key: str) -> None:
    limiter = cast(TokenBucket, getattr(request.app.state, name))
    if not limiter.allow(key):
        raise HTTPException(429, "Slow down.")


def _harden(response: Response) -> None:
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "no-store"


async def _resolve(request: Request, token: str | None, *, acting: bool) -> Guest:
    # Per address first, so a token scanner pays before any hashing or database read.
    _limit(request, "rpg_seat_rate_limiter", client_ip(request) or "unknown")
    if not token or len(token) > TOKEN_MAX:
        raise HTTPException(401, _DEAD)
    hashed = token_hash(token.strip())
    link = await _links(request).resolve(hashed)
    # A link in its after-the-end grace resolves, to read the ending; acting needs it live.
    if link is None or (acting and not link.playable(_now())):
        raise HTTPException(401, _DEAD)
    _limit(request, "rpg_seat_link_rate_limiter", link.id)
    return Guest(hashed, link)


async def guest_dep(
    request: Request,
    response: Response,
    x_seat_token: Annotated[str | None, Header(alias="X-Seat-Token")] = None,
) -> Guest:
    """A guest who acts: the link must be live."""
    _harden(response)
    return await _resolve(request, x_seat_token, acting=True)


async def reader_dep(
    request: Request,
    response: Response,
    x_seat_token: Annotated[str | None, Header(alias="X-Seat-Token")] = None,
) -> Guest:
    """A guest who reads: a live link, or one whose game ended within the grace."""
    _harden(response)
    return await _resolve(request, x_seat_token, acting=False)


GuestDep = Annotated[Guest, Depends(guest_dep)]
ReaderDep = Annotated[Guest, Depends(reader_dep)]


async def _game(request: Request, link: SeatLink) -> GameRow:
    row = await _store(request).game(SYSTEM_CTX, link.game_id)
    if row is None:
        raise HTTPException(401, _DEAD)
    return row


async def _portraits(request: Request, state: dict[str, Any]) -> dict[int, str | None]:
    store = _store(request)
    out: dict[int, str | None] = {}
    for cid in seated_characters(state):
        found = await store.character(SYSTEM_CTX, cid)
        key = found.portrait_key if found is not None else None
        out[cid] = portrait_url(cid, key)
    return out


@public_router.get("")
async def read_seat(request: Request, guest: ReaderDep, after: After = None) -> dict[str, Any]:
    row = await _game(request, guest.link)
    portraits = await _portraits(request, row.state)
    return guest_view(row, guest.link, portraits=portraits, after=after)


@public_router.get("/portrait/{character_id}")
async def seat_portrait(request: Request, guest: ReaderDep, character_id: Id) -> FileResponse:
    """A portrait, only of a character seated in this link's game."""
    row = await _game(request, guest.link)
    if character_id not in seated_characters(row.state):
        raise HTTPException(404, "no portrait")
    found = await _store(request).character(SYSTEM_CTX, character_id)
    served = serve_portrait(request, found.portrait_key if found is not None else None)
    served.headers["Referrer-Policy"] = "no-referrer"
    served.headers["X-Robots-Tag"] = "noindex, nofollow"
    return served


async def _act(
    request: Request,
    guest: Guest,
    kind: str,
    body: dict[str, Any],
    apply: Callable[[SeatMove], Awaitable[T]],
) -> T:
    """One guest move: appended under the guest's context, claimed owner-side (the link live,
    the game and seat the link's, a `move`'s turn counted in the same transaction), applied by
    the runner, then marked consumed. A refused move gives its turn back; one whose settle
    never runs (the guest hung up) keeps it spent, so hanging up is no way round the budget."""
    link = guest.link
    links = _links(request)
    if kind == "move" and link.turns_left <= 0:
        raise HTTPException(429, _SPENT)
    await links.sweep_stale(SYSTEM_CTX, link.id)
    try:
        move_id = await links.add_move(guest.token_sha256, link, kind, body)
    except SeatBusyError as exc:
        raise HTTPException(409, str(exc)) from None
    except OutOfTurnsError:
        raise HTTPException(429, _SPENT) from None
    except LinkDeadError:
        raise HTTPException(401, _DEAD) from None
    try:
        move = await links.claim(SYSTEM_CTX, move_id)
    except (LinkDeadError, OutOfTurnsError, MoveGoneError) as exc:
        await links.settle(SYSTEM_CTX, move_id, "refused", refund=False)
        if isinstance(exc, OutOfTurnsError):
            raise HTTPException(429, _SPENT) from None
        if isinstance(exc, MoveGoneError):
            raise HTTPException(409, str(exc)) from None
        raise HTTPException(401, _DEAD) from None
    outcome, refund = "refused", False

    async def run() -> T:
        nonlocal refund
        try:
            return await apply(move)
        except _REFUSALS:
            # The game said no before changing anything, so the turn was never spent.
            refund = True
            raise

    try:
        result = await _guard(run())
        outcome = "applied"
        return result
    except LinkDeadError:
        raise HTTPException(401, _DEAD) from None
    finally:
        # Anything else (a cancel, a crash) may have landed after the move applied: refunding
        # it would hand back a turn the guest already played, so it settles with none.
        await links.settle(SYSTEM_CTX, move_id, outcome, refund=refund)


@public_router.post("/move", status_code=202)
async def guest_move(request: Request, guest: GuestDep, body: GuestMoveIn) -> StatusOut:
    runner = _runner(request)

    async def apply(m: SeatMove) -> None:
        await runner.move(
            SYSTEM_CTX,
            m.game_id,
            m.body["pending_id"],
            m.body["text"],
            guest_seat=m.seat,
            guest_link=m.link_id,
        )

    await _act(request, guest, "move", body.model_dump(), apply)
    return StatusOut(status="accepted")


@public_router.post("/choose")
async def guest_choose(request: Request, guest: GuestDep, body: GuestChooseIn) -> ResultOut:
    runner = _runner(request)

    async def apply(m: SeatMove) -> str:
        b = m.body
        return await runner.choose(
            SYSTEM_CTX,
            m.game_id,
            b["pending_id"],
            push=b["push"],
            bargain=b["bargain"],
            trade=b["trade"],
            help_from=b["help"],
            resist=b["resist"],
            guest_seat=m.seat,
            guest_link=m.link_id,
        )

    return ResultOut(result=await _act(request, guest, "choose", body.model_dump(), apply))


@public_router.post("/pick")
async def guest_pick(request: Request, guest: GuestDep, body: GuestPickIn) -> dict[str, Any]:
    runner = _runner(request)

    async def apply(m: SeatMove) -> dict[str, Any]:
        return await runner.pick(
            SYSTEM_CTX,
            m.game_id,
            m.body["pending_id"],
            m.body["section"],
            guest_seat=m.seat,
            guest_link=m.link_id,
        )

    got = await _act(request, guest, "pick", body.model_dump(), apply)
    # The tapped board's faces, as the owner's pick answers: once tapped, the board has given
    # up its face, and the rest of it shows what the other sections held. Named, never passed
    # through, so nothing of a board not yet tapped can ride along.
    out: dict[str, Any] = {
        "face": got["face"],
        "faces": [int(f) for f in got.get("faces", [])],
        "done": got["done"],
    }
    if "roll" in got:
        out["roll"] = got["roll"]
    return out


@public_router.post("/help")
async def guest_help(request: Request, guest: GuestDep, body: GuestHelpIn) -> ResultOut:
    runner = _runner(request)

    async def apply(m: SeatMove) -> str:
        return await runner.help(
            SYSTEM_CTX,
            m.game_id,
            m.body["pending_id"],
            m.body["help"],
            guest_seat=m.seat,
            guest_link=m.link_id,
        )

    return ResultOut(result=await _act(request, guest, "help", body.model_dump(), apply))


def _sse(event: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n".encode()


@public_router.get("/stream")
async def guest_stream(
    request: Request, guest: ReaderDep, after: After = None
) -> StreamingResponse:
    """The owner stream's events narrowed to the seat: each transcript entry as it lands, and
    `{"state": <the read's view without its transcript>, "status"}` for each state change.
    It ends with `{"error": "link closed"}` once the link stops being live, and right after
    the state that shows the game ended (an ended link reads that much for its grace)."""
    runner, links = _runner(request), _links(request)
    row = await _game(request, guest.link)
    game = row.id
    portraits = await _portraits(request, row.state)
    streams = _streams(request.app)
    # The check and the registration, per link and per game, are one step with no await
    # between: streams opened together cannot each pass a check the others then overrun, so
    # guests never take the places kept for the owner.
    mine = streams.setdefault(guest.link.id, set())
    queue = None if len(mine) >= GUEST_STREAMS else runner.watch(game, reserve=OWNER_STREAMS)
    if queue is None:
        if not mine:
            streams.pop(guest.link.id, None)
        raise HTTPException(429, "This seat already has as many streams open as it allows.")
    mine.add(queue)
    released = False

    def release() -> None:
        nonlocal released
        if released:
            return
        released = True
        runner.unwatch(game, queue)
        mine.discard(queue)
        if not mine and streams.get(guest.link.id) is mine:
            streams.pop(guest.link.id, None)

    def state_event(current: GameRow, link: SeatLink) -> dict[str, Any]:
        view = guest_view(current, link, portraits=portraits, transcript=False)
        return {"state": view, "status": current.status}

    async def events() -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _STREAM_SECONDS
        try:
            start = 0 if after is None else after + 1
            sent = start
            for i, entry in enumerate((row.transcript or [])[start:], start=start):
                yield _sse({"index": i, "entry": guest_entry(entry)})
                sent = i + 1
            yield _sse(state_event(row, guest.link))
            current = row
            while current.status != "done" and loop.time() < deadline:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), _KEEPALIVE)
                except TimeoutError:
                    event = None
                if event is not None and "index" in event:
                    if event["index"] >= sent:
                        sent = event["index"] + 1
                        yield _sse({"index": event["index"], "entry": guest_entry(event["entry"])})
                    continue
                # A state change, a close, or a quiet spell: is the link still live? An ended
                # link still resolves for its grace, so the ending below gets through.
                link = None if event is _CLOSE else await links.resolve(guest.token_sha256)
                if link is None:
                    yield b'data: {"error": "link closed"}\n\n'
                    return
                if event is None:
                    yield b": keepalive\n\n"
                    continue
                current = GameRow(
                    current.id,
                    current.campaign_id,
                    current.kind,
                    current.title,
                    str(event.get("status", current.status)),
                    current.sessions,
                    event["state"],
                    current.updated_at,
                )
                yield _sse(state_event(current, link))
        finally:
            release()

    body = events()
    # A body the server never starts (the guest hung up before the first byte) never runs its
    # `finally`; dropping the generator gives the places back all the same.
    weakref.finalize(body, release)
    return StreamingResponse(
        body,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow",
        },
    )
