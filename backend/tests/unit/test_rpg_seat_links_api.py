"""Seat share links' routes (SCIFI_RPG_PLAN §3b, R5): the owner's mint, list and revoke, and
the guest's public seat. A security path, so every route and branch is here: a dead link is
one 401 whatever killed it, a move goes in under the guest's own token and is applied by the
runner for the link's seat only, a guest's view carries no other seat's sheet and no GM note,
and a pick answers the tapped face and nothing of its board. The stores and runner are
fakes; the policies themselves are tested on real Postgres in
`tests/integration/test_rpg_seat_links_pg.py`."""

from __future__ import annotations

import asyncio
import gc
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError, IntegrityError

from jbrain.api import rpg_games, rpg_seat_links
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.locations.ratelimit import TokenBucket
from jbrain.queue import SYSTEM_CTX
from jbrain.rpg.runner import WATCHERS_MAX, GameError, NotFoundError, RpgRunner
from jbrain.rpg.seat_links import (
    LinkDeadError,
    MoveGoneError,
    OutOfTurnsError,
    SeatBusyError,
    SeatLink,
    SeatMove,
    SqlSeatLinks,
    guest_entry,
    guest_view,
    token_hash,
)
from jbrain.rpg.store import CharacterRow, GameRow, StoreError
from jbrain.rpg.table import StalePendingError, TableError

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
# Relative to the wall clock: a link lives 24 hours from AT, and the routes read the real now.
AT = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
TOKEN = "the-guest-token"
DIGEST = "ab" * 32
SECRET_NOTE = "the GM's secret: the client set them up"


def link(**kw: Any) -> SeatLink:
    base = SeatLink(
        id="11111111-1111-1111-1111-111111111111",
        game_id=3,
        seat="s2",
        expires_at=AT + timedelta(hours=24),
        turn_budget=40,
        turns_used=0,
        status="live",
        created_at=AT,
    )
    return replace(base, **kw)


def seats() -> list[dict[str, Any]]:
    return [
        {"seat": "gm", "kind": "persona", "persona": "game_master"},
        {
            "seat": "s1",
            "kind": "owner",
            "character_id": 1,
            "sheet": {"name": "Rook", "playbook": "Pilot", "stress": 7, "trauma": ["cold"]},
        },
        {
            "seat": "s2",
            "kind": "guest",
            "character_id": 2,
            "sheet": {"name": "Vex", "playbook": "Muscle", "stress": 1},
        },
        {"seat": "s3", "kind": "empty"},
    ]


def game_row(pending_seat: str | None = "s2", status: str = "waiting") -> GameRow:
    pending = None
    if pending_seat:
        pending = {"id": "p1", "seat": pending_seat, "type": "move"}
    return GameRow(
        3,
        7,
        "starter",
        "The Lantern job",
        status,
        1,
        {
            "seats": seats(),
            "scene": {"title": "Dock", "number": 1, "summary_so_far": ""},
            "spotlight": {"seat": pending_seat, "since": "x"} if pending_seat else None,
            "clocks": [{"id": "c1", "name": "Patrol", "segments": 6, "filled": 2}],
            "ship": {"name": "The Magpie"},
            "pending": pending,
            "queued": False,
            "budget": {"turns": 3, "turn_cap": 120},
            "table": {"open_roll": {"secret": "runner bookkeeping"}},
        },
        AT,
        [
            {"t": "narration", "seat": "gm", "text": "Dust."},
            {"t": "speech", "seat": "s1", "text": "Go."},
        ],
    )


class Links:
    def __init__(self) -> None:
        self.live: SeatLink | None = link()
        self.calls: list[tuple[Any, ...]] = []
        self.add_error: Exception | None = None
        self.claim_error: Exception | None = None
        self.revoked: tuple[SeatLink, bool] | None = (link(), True)
        self.moves: dict[str, tuple[str, dict[str, Any]]] = {}

    async def resolve(self, hashed: str) -> SeatLink | None:
        self.calls.append(("resolve", hashed))
        return self.live if hashed == token_hash(TOKEN) else None

    async def add_move(self, hashed: str, lk: SeatLink, kind: str, body: dict[str, Any]) -> str:
        self.calls.append(("add_move", hashed, lk.id, kind, body))
        if self.add_error is not None:
            raise self.add_error
        move_id = f"m{len(self.moves)}"
        self.moves[move_id] = (kind, body)
        return move_id

    async def claim(self, ctx: SessionContext, move_id: str) -> SeatMove:
        self.calls.append(("claim", ctx, move_id))
        if self.claim_error is not None:
            raise self.claim_error
        kind, body = self.moves[move_id]
        # The game and seat are the link's, whatever the request said.
        return SeatMove(move_id, link().id, 3, "s2", kind, body)

    async def settle(
        self, ctx: SessionContext, move_id: str, outcome: str, *, refund: bool
    ) -> None:
        self.calls.append(("settle", ctx, move_id, outcome, refund))

    async def sweep_stale(self, ctx: SessionContext, link_id: str) -> None:
        self.calls.append(("sweep", ctx, link_id))

    async def mint(
        self, ctx: SessionContext, game: int, seat: str, *, hours: int, turn_budget: int
    ) -> tuple[str, SeatLink]:
        self.calls.append(("mint", ctx, game, seat, hours, turn_budget))
        return "fresh-token", link(seat=seat, turn_budget=turn_budget)

    async def links(self, ctx: SessionContext, game: int) -> list[SeatLink]:
        self.calls.append(("links", ctx, game))
        return [
            link(),
            link(id="22222222-2222-2222-2222-222222222222", seat="s1", status="revoked"),
            link(id="33333333-3333-3333-3333-333333333333", expires_at=AT - timedelta(hours=1)),
        ]

    async def revoke(self, ctx: SessionContext, link_id: str) -> tuple[SeatLink, bool] | None:
        self.calls.append(("revoke", ctx, link_id))
        return self.revoked

    async def suspend(self, ctx: SessionContext, game: int, seat: str) -> list[str]:
        self.calls.append(("suspend", ctx, game, seat))
        return [link().id]


class Store:
    def __init__(self) -> None:
        self.row: GameRow | None = game_row()
        self.seen: list[SessionContext] = []

    async def game(self, ctx: SessionContext, number: int) -> GameRow | None:
        self.seen.append(ctx)
        return self.row if number == 3 else None

    async def character(self, ctx: SessionContext, number: int) -> CharacterRow | None:
        self.seen.append(ctx)
        if number not in (1, 2):
            return None
        return CharacterRow(number, "x", {}, {}, DIGEST if number == 2 else None, AT)


class Runner:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.raise_: Exception | None = None
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.full = False
        self.pick_done = False
        self.extra: dict[str, Any] = {}

    def _go(self, *call: Any) -> None:
        self.calls.append(call)
        if self.raise_ is not None:
            raise self.raise_

    async def seat_guest(self, ctx: SessionContext, game: int, seat: str) -> None:
        self._go("seat_guest", ctx, game, seat)

    async def unseat_guest(self, ctx: SessionContext, game: int, seat: str) -> None:
        self._go("unseat_guest", ctx, game, seat)

    async def take(self, ctx: SessionContext, game: int, seat: str) -> None:
        self._go("take", ctx, game, seat)

    async def hand(self, ctx: SessionContext, game: int, seat: str, persona: str) -> None:
        self._go("hand", ctx, game, seat, persona)

    async def move(
        self, ctx: SessionContext, game: int, pending: str, text: str, **kw: Any
    ) -> None:
        self._go("move", ctx, game, pending, text, kw)

    async def choose(self, ctx: SessionContext, game: int, pending: str, **kw: Any) -> str:
        self._go("choose", ctx, game, pending, kw)
        return "pick"

    async def pick(
        self, ctx: SessionContext, game: int, pending: str, section: int, **kw: Any
    ) -> dict:
        self._go("pick", ctx, game, pending, section, kw)
        out: dict[str, Any] = {
            "face": 4,
            "faces": [1, 2, 3, 4, 5, 6],
            "done": self.pick_done,
            **self.extra,
        }
        if self.pick_done:
            out["roll"] = {"t": "roll", "outcome": "success"}
        return out

    async def help(
        self, ctx: SessionContext, game: int, pending: str, help_: bool, **kw: Any
    ) -> str:
        self._go("help", ctx, game, pending, help_, kw)
        return "rolled"

    def watch(self, game: int, *, reserve: int = 0) -> asyncio.Queue[dict[str, Any]] | None:
        self.calls.append(("watch", game, reserve))
        return None if self.full else self.queue

    def unwatch(self, game: int, queue: Any) -> None:
        self.calls.append(("unwatch", game))


class Blobs:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path_for(self, key: str) -> Path:
        return self.root / key


def app_with(
    runner: Runner | None = None,
    store: Store | None = None,
    links: Links | None = None,
    *,
    tmp: Path | None = None,
    owner: bool = True,
) -> FastAPI:
    app = FastAPI()
    app.include_router(rpg_seat_links.router, prefix="/api")
    app.include_router(rpg_seat_links.public_router, prefix="/api")
    app.include_router(rpg_games.router, prefix="/api")
    for name, value in (("rpg_runner", runner), ("rpg", store), ("rpg_seat_links", links)):
        if value is not None:
            setattr(app.state, name, value)
    app.state.rpg_seat_rate_limiter = TokenBucket(capacity=1000, refill_per_sec=1.0)
    app.state.rpg_seat_link_rate_limiter = TokenBucket(capacity=1000, refill_per_sec=1.0)
    if tmp is not None:
        app.state.rpg_portraits = Blobs(tmp)

    def deny() -> PrincipalInfo:
        raise HTTPException(403, "no")

    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else deny
    app.dependency_overrides[current_debug_principal] = deny
    return app


def world(**kw: Any) -> tuple[Runner, Store, Links, TestClient]:
    runner, store, links = Runner(), Store(), Links()
    return runner, store, links, TestClient(app_with(runner, store, links, **kw))


H = {"X-Seat-Token": TOKEN}

OWNER_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", "/api/rpg/games/3/seats/s2/link", {"hours": 2, "turn_budget": 5}),
    ("GET", "/api/rpg/games/3/links", None),
    ("DELETE", f"/api/rpg/links/{link().id}", None),
]
GUEST_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/rpg-seat", None),
    ("GET", "/api/rpg-seat/portrait/2", None),
    ("POST", "/api/rpg-seat/move", {"pending_id": "p1", "text": "I swing."}),
    ("POST", "/api/rpg-seat/choose", {"pending_id": "p1", "push": True}),
    ("POST", "/api/rpg-seat/pick", {"pending_id": "p1", "section": 1}),
    ("POST", "/api/rpg-seat/help", {"pending_id": "p1", "help": True}),
    ("GET", "/api/rpg-seat/stream", None),
]


# ---------- the owner's routes ----------


@pytest.mark.parametrize(("method", "path", "body"), OWNER_ROUTES)
def test_the_owner_routes_refuse_anyone_but_the_owner(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    runner, store, links = Runner(), Store(), Links()
    client = TestClient(app_with(runner, store, links, owner=False))
    # A guest's token is no owner credential either.
    assert client.request(method, path, json=body, headers=H).status_code == 403
    assert runner.calls == [] and links.calls == []


def test_minting_seats_a_guest_and_shows_the_token_once() -> None:
    runner, _, links, client = world()
    got = client.post("/api/rpg/games/3/seats/s2/link", json={"hours": 2, "turn_budget": 5})
    assert got.status_code == 201
    assert got.json()["token"] == "fresh-token" and got.json()["turn_budget"] == 5
    assert got.json()["seat"] == "s2" and got.headers["cache-control"] == "no-store"
    assert runner.calls[0][0] == "seat_guest" and runner.calls[0][2:] == (3, "s2")
    assert runner.calls[0][1].principal_id == "o1"
    mint = next(c for c in links.calls if c[0] == "mint")
    assert mint[2:] == (3, "s2", 2, 5)
    # The defaults, and the limits on each.
    client.post("/api/rpg/games/3/seats/s1/link")
    assert links.calls[-1][2:] == (3, "s1", 24, 40)
    for bad in ({"hours": 0}, {"hours": 169}, {"turn_budget": 0}, {"turn_budget": 201}):
        assert client.post("/api/rpg/games/3/seats/s1/link", json=bad).status_code == 422
    assert client.post("/api/rpg/games/3/seats/gm/link").status_code == 422


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (NotFoundError("no game"), 404),
        (TableError("s3 is not a filled crew seat"), 422),
        (StalePendingError("finish picking"), 409),
    ],
)
def test_a_seat_that_cannot_be_a_guest_s_mints_nothing(error: Exception, status: int) -> None:
    runner, _, links, client = world()
    runner.raise_ = error
    assert client.post("/api/rpg/games/3/seats/s3/link").status_code == status
    assert not any(c[0] == "mint" for c in links.calls)


def test_the_list_never_carries_a_token_and_says_expired() -> None:
    _, _, _, client = world()
    got = client.get("/api/rpg/games/3/links").json()
    assert [g["status"] for g in got] == ["live", "revoked", "expired"]
    assert all("token" not in g and set(g) >= {"link_id", "turns_used"} for g in got)


def test_revoking_gives_the_seat_back_and_twice_changes_nothing() -> None:
    runner, _, links, client = world()
    assert client.delete(f"/api/rpg/links/{link().id}").status_code == 204
    assert runner.calls[-1][0] == "unseat_guest" and runner.calls[-1][2:] == (3, "s2")
    runner.calls.clear()
    links.revoked = (link(status="revoked"), False)
    assert client.delete(f"/api/rpg/links/{link().id}").status_code == 204
    assert runner.calls == []
    links.revoked = None
    assert client.delete("/api/rpg/links/nope").status_code == 404


def test_taking_or_handing_a_seat_suspends_its_link_and_closes_its_streams() -> None:
    runner, _, links, client = world()
    app: Any = client.app
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    rpg_seat_links._streams(app)[link().id] = {queue}
    assert client.post("/api/rpg/games/3/seats/s2/take").status_code == 200
    assert links.calls[-1][0] == "suspend" and links.calls[-1][2:] == (3, "s2")
    assert queue.get_nowait() is rpg_seat_links._CLOSE
    assert (
        client.post("/api/rpg/games/3/seats/s2/hand", json={"persona": "jerv"}).status_code == 200
    )
    assert links.calls[-1][0] == "suspend"
    # A box with no seat links has nothing to suspend.
    bare = TestClient(app_with(Runner(), Store(), None))
    assert bare.post("/api/rpg/games/3/seats/s2/take").status_code == 200


def test_a_full_stream_queue_is_left_to_its_own_recheck() -> None:
    app = FastAPI()
    full: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1)
    full.put_nowait({"state": {}})
    rpg_seat_links._streams(app)["x"] = {full}
    rpg_seat_links.close_streams(app, ["x", "unknown"])
    assert full.qsize() == 1


@pytest.mark.parametrize(("method", "path", "body"), [*OWNER_ROUTES, *GUEST_ROUTES[:1]])
def test_a_box_without_the_game_is_a_503(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    client = TestClient(app_with(None, None, None))
    assert client.request(method, path, json=body, headers=H).status_code == 503
    if not path.endswith("/links"):
        # The links alone are no game: minting needs the runner, reading the store.
        only_links = TestClient(app_with(None, None, Links()))
        assert only_links.request(method, path, json=body, headers=H).status_code == 503


# ---------- the guest ----------


@pytest.mark.parametrize(("method", "path", "body"), GUEST_ROUTES)
@pytest.mark.parametrize("token", [None, "", "wrong", "x" * 200, "dead"])
def test_every_guest_route_is_one_401_for_any_link_that_is_not_live(
    method: str, path: str, body: dict[str, Any] | None, token: str | None
) -> None:
    runner, store, links, client = world()
    headers = {} if token is None else {"X-Seat-Token": token}
    if token == "dead":
        # Expired, revoked, suspended and ended all resolve to nothing (the policy's work).
        links.live = None
        headers = H
    got = client.request(method, path, json=body, headers=headers)
    assert got.status_code == 401
    assert got.json() == {"detail": "This seat link is not live."}
    assert runner.calls == [] and store.seen == []
    assert not any(c[0] == "add_move" for c in links.calls)


@pytest.mark.parametrize(("method", "path", "body"), GUEST_ROUTES)
def test_the_token_is_never_read_from_the_path_or_query(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    _, _, _, client = world()
    got = client.request(method, f"{path}?token={TOKEN}&x_seat_token={TOKEN}", json=body)
    assert got.status_code == 401


def test_the_guest_routes_are_limited_per_address_and_per_link() -> None:
    _, _, links, client = world()
    app: Any = client.app
    app.state.rpg_seat_rate_limiter = TokenBucket(capacity=2, refill_per_sec=0.0)
    assert client.get("/api/rpg-seat", headers=H).status_code == 200
    assert client.get("/api/rpg-seat", headers={"X-Seat-Token": "wrong"}).status_code == 401
    # Past the address's share, not even a token lookup happens.
    looked = len(links.calls)
    assert client.get("/api/rpg-seat", headers=H).status_code == 429
    assert len(links.calls) == looked
    app.state.rpg_seat_rate_limiter = TokenBucket(capacity=100, refill_per_sec=0.0)
    app.state.rpg_seat_link_rate_limiter = TokenBucket(capacity=1, refill_per_sec=0.0)
    assert client.get("/api/rpg-seat", headers=H).status_code == 200
    assert client.get("/api/rpg-seat", headers=H).status_code == 429


def test_the_guest_reads_its_seat_and_only_its_seat() -> None:
    _, store, _, client = world()
    got = client.get("/api/rpg-seat", headers=H)
    assert got.status_code == 200
    assert got.headers["referrer-policy"] == "no-referrer"
    assert got.headers["x-robots-tag"] == "noindex, nofollow"
    assert got.headers["cache-control"] == "no-store"
    view = got.json()
    assert view["game"] == {
        "id": 3,
        "title": "The Lantern job",
        "status": "waiting",
        "kind": "starter",
    }
    assert view["seat"] == "s2" and view["you"]["sheet"]["name"] == "Vex"
    assert view["you"]["portrait_url"] == f"/api/rpg-seat/portrait/2?v={DIGEST[:12]}"
    assert view["table"] == [
        # The GM by its table name only: never its persona id or voice.
        {"seat": "gm", "kind": "persona", "name": "Vesper", "playbook": None, "portrait_url": None},
        {"seat": "s1", "kind": "owner", "name": "Rook", "playbook": "Pilot", "portrait_url": None},
        {
            "seat": "s2",
            "kind": "guest",
            "name": "Vex",
            "playbook": "Muscle",
            "portrait_url": f"/api/rpg-seat/portrait/2?v={DIGEST[:12]}",
        },
    ]
    assert view["pending"]["id"] == "p1" and view["turns_left"] == 40
    assert len(view["transcript"]) == 2
    body = json.dumps(view)
    # No other seat's sheet, no runner bookkeeping, nothing of the game's budget.
    assert "cold" not in body and '"stress": 7' not in body and "bookkeeping" not in body
    assert all(ctx is SYSTEM_CTX for ctx in store.seen)
    tail = client.get("/api/rpg-seat?after=0", headers=H).json()
    assert tail["offset"] == 1 and tail["transcript"] == [
        {"t": "speech", "seat": "s1", "text": "Go."}
    ]


def test_another_seat_s_pending_is_not_the_guest_s() -> None:
    _, store, _, client = world()
    store.row = game_row(pending_seat="s1")
    assert client.get("/api/rpg-seat", headers=H).json()["pending"] is None
    store.row = game_row(pending_seat=None)
    assert client.get("/api/rpg-seat", headers=H).json()["pending"] is None


def test_a_link_whose_game_is_gone_is_a_401() -> None:
    _, store, _, client = world()
    store.row = None
    for method, path, body in GUEST_ROUTES:
        if path.endswith(("/move", "/choose", "/pick", "/help")):
            continue
        assert client.request(method, path, json=body, headers=H).status_code == 401, path


def test_the_guest_view_never_carries_gm_notes_or_another_seat_s_sheet() -> None:
    row = game_row()
    # Even a state a later change fills with secrets leaks nothing unnamed.
    row.state["gm_notes"] = [{"text": SECRET_NOTE}]
    row.state["seats"][1]["sheet"]["notes"] = SECRET_NOTE
    view = guest_view(row, link(), portraits={})
    assert SECRET_NOTE not in json.dumps(view)
    assert "transcript" in view
    assert "transcript" not in guest_view(row, link(), portraits={}, transcript=False)


def test_a_guest_never_reads_a_model_s_thinking() -> None:
    row = game_row()
    row.state["context"] = {"gm": {"prompt": 9, "model": "m"}}
    secret = {"t": "thought", "seat": "gm", "kind": "gm", "text": SECRET_NOTE, "at": "x"}
    row = replace(row, transcript=[*(row.transcript or []), secret])
    view = guest_view(row, link(), portraits={})
    assert SECRET_NOTE not in json.dumps(view)
    assert view["transcript"][-1] == {"t": "thought", "seat": "gm", "at": "x"}
    assert "context" not in view
    assert guest_entry({"t": "speech", "seat": "s1", "text": "hi"})["text"] == "hi"


def test_portraits_are_only_of_characters_at_this_table(tmp_path: Path) -> None:
    _, _, _, client = world(tmp=tmp_path)
    (tmp_path / DIGEST).write_bytes(b"RIFF....WEBP")
    got = client.get(f"/api/rpg-seat/portrait/2?v={DIGEST[:12]}", headers=H)
    assert got.status_code == 200 and got.content == b"RIFF....WEBP"
    assert got.headers["referrer-policy"] == "no-referrer"
    # Seated with no portrait; not seated at this table at all.
    assert client.get("/api/rpg-seat/portrait/1", headers=H).status_code == 404
    assert client.get("/api/rpg-seat/portrait/9", headers=H).status_code == 404


def test_a_guest_move_goes_in_under_its_token_and_is_applied_for_its_seat() -> None:
    runner, _, links, client = world()
    got = client.post(
        "/api/rpg-seat/move", json={"pending_id": "p1", "text": "I swing."}, headers=H
    )
    assert got.status_code == 202 and got.json() == {"status": "accepted"}
    add = next(c for c in links.calls if c[0] == "add_move")
    assert add[1] == token_hash(TOKEN) and add[3] == "move"
    # The link rides along, for the runner to re-check under the game's lock.
    assert runner.calls == [
        ("move", SYSTEM_CTX, 3, "p1", "I swing.", {"guest_seat": "s2", "guest_link": link().id}),
    ]
    # The turn was counted at the claim; an applied move gives nothing back.
    assert links.calls[-1] == ("settle", SYSTEM_CTX, "m0", "applied", False)
    assert ("sweep", SYSTEM_CTX, link().id) in links.calls


def test_the_rest_of_a_turn_goes_through_and_counts_no_turn() -> None:
    runner, _, links, client = world()
    got = client.post(
        "/api/rpg-seat/choose",
        json={"pending_id": "p1", "push": True, "trade": "effect", "help": "s1"},
        headers=H,
    )
    assert got.json() == {"result": "pick"}
    assert runner.calls[-1][4] == {
        "push": True,
        "bargain": False,
        "trade": "effect",
        "help_from": "s1",
        "resist": None,
        "guest_seat": "s2",
        "guest_link": link().id,
    }
    assert links.calls[-1][-2:] == ("applied", False)
    got = client.post("/api/rpg-seat/help", json={"pending_id": "p1", "help": False}, headers=H)
    assert got.json() == {"result": "rolled"}
    assert runner.calls[-1][:5] == ("help", SYSTEM_CTX, 3, "p1", False)
    resist = client.post(
        "/api/rpg-seat/choose", json={"pending_id": "p1", "resist": True}, headers=H
    )
    assert resist.status_code == 200 and runner.calls[-1][4]["resist"] is True


def test_a_guest_pick_answers_the_tapped_board_and_nothing_of_the_next() -> None:
    runner, _, _, client = world()
    got = client.post("/api/rpg-seat/pick", json={"pending_id": "p1", "section": 3}, headers=H)
    # The tapped board's faces, as the owner's pick shows them once the tap is made.
    assert got.json() == {"face": 4, "faces": [1, 2, 3, 4, 5, 6], "done": False}
    assert runner.calls[-1] == (
        "pick",
        SYSTEM_CTX,
        3,
        "p1",
        3,
        {"guest_seat": "s2", "guest_link": link().id},
    )
    runner.pick_done = True
    # Whatever else the runner's answer carried (a board not yet tapped) stays home.
    runner.extra = {"boards": [[9, 9, 9]], "next": [7, 7]}
    got = client.post("/api/rpg-seat/pick", json={"pending_id": "p1", "section": 0}, headers=H)
    assert got.json() == {
        "face": 4,
        "faces": [1, 2, 3, 4, 5, 6],
        "done": True,
        "roll": {"t": "roll", "outcome": "success"},
    }


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (StalePendingError("not your turn"), 409),
        (TableError("push or bargain"), 422),
        (GameError("the game is paused"), 422),
        (NotFoundError("no game"), 404),
        (LinkDeadError("revoked under the lock"), 401),
    ],
)
def test_a_refused_guest_move_maps_to_http_and_is_settled_refused(
    error: Exception, status: int
) -> None:
    runner, _, links, client = world()
    runner.raise_ = error
    got = client.post("/api/rpg-seat/move", json={"pending_id": "p1", "text": "x"}, headers=H)
    assert got.status_code == status
    # A refused move gives back the turn its claim counted.
    assert links.calls[-1] == ("settle", SYSTEM_CTX, "m0", "refused", True)


def test_a_move_that_fails_otherwise_keeps_its_turn_spent() -> None:
    # A store error may follow an applied move, so it is no refusal: no turn comes back.
    runner, _, links, client = world()
    runner.raise_ = StoreError("save failed")
    got = client.post("/api/rpg-seat/move", json={"pending_id": "p1", "text": "x"}, headers=H)
    assert got.status_code == 422
    assert links.calls[-1] == ("settle", SYSTEM_CTX, "m0", "refused", False)


async def test_a_move_cancelled_after_it_applied_gives_no_turn_back() -> None:
    # The guest hung up while the runner was finishing a move it had already applied: the
    # cancel must not refund a turn that was played.
    runner, store, links = Runner(), Store(), Links()
    app = app_with(runner, store, links)
    applied: list[str] = []

    async def apply(m: SeatMove) -> None:
        applied.append(m.id)
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await rpg_seat_links._act(_Request(app, 0), guest(), "move", {"text": "x"}, apply)  # type: ignore[arg-type]
    assert applied == ["m0"]
    assert links.calls[-1] == ("settle", SYSTEM_CTX, "m0", "refused", False)


def test_a_guest_move_is_refused_when_busy_dead_or_out_of_turns() -> None:
    runner, _, links, client = world()
    move = {"pending_id": "p1", "text": "x"}
    links.add_error = SeatBusyError("in flight")
    assert client.post("/api/rpg-seat/move", json=move, headers=H).status_code == 409
    links.add_error = LinkDeadError("gone")
    assert client.post("/api/rpg-seat/move", json=move, headers=H).status_code == 401
    # The policy refused a live link that has just spent its last turn: the turns' 429, so
    # the guest page keeps its token, not the dead link's 401.
    links.add_error = OutOfTurnsError("spent")
    got = client.post("/api/rpg-seat/move", json=move, headers=H)
    assert got.status_code == 429 and "turns" in got.json()["detail"]
    links.add_error = None
    links.claim_error = LinkDeadError("gone")
    assert client.post("/api/rpg-seat/move", json=move, headers=H).status_code == 401
    # Nothing was counted, so nothing is given back.
    assert links.calls[-1][-2:] == ("refused", False)
    links.claim_error = OutOfTurnsError("spent")
    got = client.post("/api/rpg-seat/move", json=move, headers=H)
    assert got.status_code == 429 and "turns" in got.json()["detail"]
    assert links.calls[-1][-2:] == ("refused", False)
    links.claim_error = MoveGoneError("too slow")
    assert client.post("/api/rpg-seat/move", json=move, headers=H).status_code == 409
    links.claim_error = None
    links.live = link(turns_used=40)
    assert client.post("/api/rpg-seat/move", json=move, headers=H).status_code == 429
    # A spent budget still lets the guest finish the roll it is in.
    pick = {"pending_id": "p1", "section": 1}
    assert client.post("/api/rpg-seat/pick", json=pick, headers=H).status_code == 200
    assert runner.calls[-1][0] == "pick"


def test_a_guest_s_text_is_capped() -> None:
    runner, _, links, client = world()
    long = {"pending_id": "p1", "text": "x" * 2001}
    assert client.post("/api/rpg-seat/move", json=long, headers=H).status_code == 422
    empty = {"pending_id": "p1", "text": ""}
    assert client.post("/api/rpg-seat/move", json=empty, headers=H).status_code == 422
    assert runner.calls == [] and not any(c[0] == "add_move" for c in links.calls)


# ---------- the guest's stream ----------


class _Request:
    def __init__(self, app: FastAPI, polls: int) -> None:
        self.app = app
        self._polls = polls

    async def is_disconnected(self) -> bool:
        self._polls -= 1
        return self._polls < 0


async def _read(response: Any) -> list[Any]:
    out: list[Any] = []
    async for chunk in response.body_iterator:
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        out.append(json.loads(text[6:]) if text.startswith("data: ") else text)
    return out


def guest() -> rpg_seat_links.Guest:
    return rpg_seat_links.Guest(token_hash(TOKEN), link())


async def test_the_stream_sends_the_seat_s_view_and_new_entries_once() -> None:
    runner, store, links = Runner(), Store(), Links()
    app = app_with(runner, store, links)
    await runner.queue.put({"index": 0, "entry": {"t": "narration"}})
    await runner.queue.put({"index": 2, "entry": {"t": "speech", "seat": "s2"}})
    full = dict(game_row(pending_seat="s1").state)
    await runner.queue.put({"state": full, "status": "playing"})
    response = await rpg_seat_links.guest_stream(_Request(app, 3), guest(), after=0)  # type: ignore[arg-type]
    assert response.headers["referrer-policy"] == "no-referrer"
    events = await _read(response)
    assert events[0] == {"index": 1, "entry": {"t": "speech", "seat": "s1", "text": "Go."}}
    assert events[1]["status"] == "waiting" and events[1]["state"]["pending"]["id"] == "p1"
    assert "transcript" not in events[1]["state"]
    assert events[2] == {"index": 2, "entry": {"t": "speech", "seat": "s2"}}
    assert events[3]["status"] == "playing" and events[3]["state"]["pending"] is None
    assert "cold" not in json.dumps(events[3]) and "bookkeeping" not in json.dumps(events[3])
    assert runner.calls[-1] == ("unwatch", 3)
    assert rpg_seat_links._streams(app) == {}


async def test_the_stream_closes_when_the_link_stops_being_live() -> None:
    runner, store, links = Runner(), Store(), Links()
    app = app_with(runner, store, links)
    await runner.queue.put({"state": game_row().state, "status": "done"})
    links.live = None
    events = await _read(await rpg_seat_links.guest_stream(_Request(app, 9), guest()))  # type: ignore[arg-type]
    assert events[-1] == {"error": "link closed"}
    # A revoke closes it at once, without asking the database.
    links.live = link()
    await runner.queue.put(rpg_seat_links._CLOSE)
    looked = sum(1 for c in links.calls if c[0] == "resolve")
    events = await _read(await rpg_seat_links.guest_stream(_Request(app, 9), guest()))  # type: ignore[arg-type]
    assert events[-1] == {"error": "link closed"}
    assert sum(1 for c in links.calls if c[0] == "resolve") == looked


async def test_a_quiet_stream_rechecks_its_link_and_keeps_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rpg_seat_links, "_KEEPALIVE", 0.01)
    runner, store, links = Runner(), Store(), Links()
    app = app_with(runner, store, links)
    events = await _read(await rpg_seat_links.guest_stream(_Request(app, 2), guest()))  # type: ignore[arg-type]
    assert ": keepalive\n\n" in events
    links.live = None
    events = await _read(await rpg_seat_links.guest_stream(_Request(app, 2), guest()))  # type: ignore[arg-type]
    assert events[-1] == {"error": "link closed"}


async def test_a_stream_ends_at_its_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rpg_seat_links, "_STREAM_SECONDS", 0)
    runner, store, links = Runner(), Store(), Links()
    app = app_with(runner, store, links)
    events = await _read(await rpg_seat_links.guest_stream(_Request(app, 9), guest()))  # type: ignore[arg-type]
    assert len(events) == 3 and runner.calls[-1] == ("unwatch", 3)


async def test_a_guest_gets_few_streams_and_never_the_owner_s_places() -> None:
    runner, store, links = Runner(), Store(), Links()
    app = app_with(runner, store, links)
    rpg_seat_links._streams(app)[link().id] = {asyncio.Queue(), asyncio.Queue()}
    with pytest.raises(HTTPException) as crowded:
        await rpg_seat_links.guest_stream(_Request(app, 1), guest())  # type: ignore[arg-type]
    assert crowded.value.status_code == 429
    rpg_seat_links._streams(app).clear()
    runner.full = True
    with pytest.raises(HTTPException) as full:
        await rpg_seat_links.guest_stream(_Request(app, 1), guest())  # type: ignore[arg-type]
    assert full.value.status_code == 429
    assert ("watch", 3, rpg_seat_links.OWNER_STREAMS) in runner.calls
    # A refused stream leaves no empty entry behind for its link.
    assert rpg_seat_links._streams(app) == {}


class _SlowStore(Store):
    """Every read yields, so streams opened together interleave at each await."""

    async def game(self, ctx: SessionContext, number: int) -> GameRow | None:
        await asyncio.sleep(0)
        return await super().game(ctx, number)

    async def character(self, ctx: SessionContext, number: int) -> CharacterRow | None:
        await asyncio.sleep(0)
        return await super().character(ctx, number)


class _CountingRunner(Runner):
    """The real runner's watch places, so the cap is the one the box enforces."""

    def __init__(self) -> None:
        super().__init__()
        self.real = RpgRunner(router=None, store=None, settings={})  # type: ignore[arg-type]

    def watch(self, game: int, *, reserve: int = 0) -> asyncio.Queue[dict[str, Any]] | None:
        return self.real.watch(game, reserve=reserve)

    def unwatch(self, game: int, queue: Any) -> None:
        self.real.unwatch(game, queue)


async def test_streams_opened_together_never_take_the_owner_s_places(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rpg_seat_links, "_KEEPALIVE", 0.01)
    runner, store, links = _CountingRunner(), _SlowStore(), Links()
    app = app_with(runner, store, links)
    guests = [
        rpg_seat_links.Guest(f"{n:064x}", link(id=f"00000000-0000-0000-0000-{n:012d}"))
        for n in range(6)
    ]

    async def open_one(g: rpg_seat_links.Guest) -> Any:
        try:
            return await rpg_seat_links.guest_stream(_Request(app, 1), g)  # type: ignore[arg-type]
        except HTTPException as exc:
            return exc.status_code

    # Six links, three streams each, all at once: far more than the game has places for.
    got = await asyncio.gather(*(open_one(g) for g in guests for _ in range(3)))
    opened = [r for r in got if not isinstance(r, int)]
    guest_places = WATCHERS_MAX - rpg_seat_links.OWNER_STREAMS
    assert len(opened) == guest_places
    assert sorted(r for r in got if isinstance(r, int)) == [429] * (len(got) - guest_places)
    assert len(runner.real._watchers[3]) == guest_places
    assert all(
        len(q) <= rpg_seat_links.GUEST_STREAMS for q in rpg_seat_links._streams(app).values()
    )
    # The owner's own places are still there.
    assert runner.real.can_watch(3)
    # Each stream gives its place back when it ends.
    for response in opened:
        await _read(response)
    assert 3 not in runner.real._watchers and rpg_seat_links._streams(app) == {}


async def test_a_stream_never_started_still_gives_its_place_back() -> None:
    runner, store, links = _CountingRunner(), Store(), Links()
    app = app_with(runner, store, links)
    response = await rpg_seat_links.guest_stream(_Request(app, 1), guest())  # type: ignore[arg-type]
    assert len(runner.real._watchers[3]) == 1
    # The guest hung up before the first byte: the body is dropped unread.
    del response
    gc.collect()
    assert 3 not in runner.real._watchers and rpg_seat_links._streams(app) == {}


def test_the_stream_route_answers_over_http() -> None:
    runner, _, _, client = world()
    runner.full = True
    assert client.get("/api/rpg-seat/stream", headers=H).status_code == 429


# ---------- after the game ends ----------


def test_an_ended_link_still_reads_the_ending_but_can_do_nothing() -> None:
    runner, store, links, client = world()
    # The policy resolves an ended link for its grace (migration 0285); past it, nothing.
    links.live = link(status="ended")
    store.row = game_row(pending_seat=None, status="done")
    got = client.get("/api/rpg-seat", headers=H)
    assert got.status_code == 200 and got.json()["game"]["status"] == "done"
    assert client.get("/api/rpg-seat/portrait/1", headers=H).status_code == 404
    for method, path, body in GUEST_ROUTES:
        if path.endswith(("/move", "/choose", "/pick", "/help")):
            got = client.request(method, path, json=body, headers=H)
            assert got.status_code == 401, path
            assert got.json() == {"detail": "This seat link is not live."}
    assert runner.calls == [] and not any(c[0] == "add_move" for c in links.calls)
    # A live link past its time acts no more either, should one ever resolve.
    links.live = link(expires_at=AT - timedelta(hours=1))
    move = {"pending_id": "p1", "text": "x"}
    assert client.post("/api/rpg-seat/move", json=move, headers=H).status_code == 401


async def test_the_stream_of_an_ended_game_shows_the_ending_and_stops() -> None:
    runner, store, links = Runner(), Store(), Links()
    app = app_with(runner, store, links)
    links.live = link(status="ended")
    store.row = game_row(pending_seat=None, status="done")
    events = await _read(await rpg_seat_links.guest_stream(_Request(app, 9), guest()))  # type: ignore[arg-type]
    assert events[-1]["status"] == "done" and runner.calls[-1] == ("unwatch", 3)
    # A game that ends while watched: its last state goes out, through the ended link's grace.
    links.live = link()
    store.row = game_row()
    await runner.queue.put({"state": game_row(pending_seat=None).state, "status": "done"})
    await runner.queue.put({"index": 9, "entry": {"t": "speech"}})
    resolve_ended = link(status="ended")

    async def ended(hashed: str) -> SeatLink | None:
        return resolve_ended

    links.resolve = ended  # type: ignore[method-assign]
    events = await _read(await rpg_seat_links.guest_stream(_Request(app, 9), guest()))  # type: ignore[arg-type]
    assert events[-1]["status"] == "done" and events[-1]["state"]["game"]["status"] == "done"
    assert {"index": 9, "entry": {"t": "speech"}} not in events


# ---------- the store's reading of a refused insert ----------


class _PgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


class _Session:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def begin(self) -> _Session:
        return self

    async def execute(self, statement: Any, params: Any = None) -> None:
        if "INSERT" in str(statement):
            raise self.error


def _store_raising(error: Exception, now: SeatLink | None) -> Any:
    store = SqlSeatLinks(lambda: _Session(error))  # type: ignore[arg-type]

    async def resolve(hashed: str) -> SeatLink | None:
        return now

    store.resolve = resolve  # type: ignore[method-assign]
    return store


def _refused(sqlstate: str) -> DBAPIError:
    return DBAPIError("INSERT", {}, _PgError(sqlstate))


@pytest.mark.parametrize(
    ("error", "now", "kind", "raised"),
    [
        # The policy refused it and the link is gone, or ended: dead.
        (_refused("42501"), None, "move", LinkDeadError),
        (_refused("42501"), link(status="ended"), "pick", LinkDeadError),
        # The policy refused a live link's move because its turns are spent: not dead.
        (_refused("42501"), link(turns_used=40), "move", OutOfTurnsError),
        # Refused with turns left: the move named another link, game or seat than its own.
        (_refused("42501"), link(), "move", LinkDeadError),
        (_refused("42501"), link(turns_used=40), "pick", LinkDeadError),
        # Any other database failure is never read as a dead link.
        (_refused("57P01"), None, "move", DBAPIError),
        (DBAPIError("INSERT", {}, Exception("no sqlstate")), None, "move", DBAPIError),
        (IntegrityError("INSERT", {}, _PgError("23505")), None, "move", SeatBusyError),
    ],
)
async def test_add_move_says_dead_only_when_the_link_is(
    error: Exception, now: SeatLink | None, kind: str, raised: type[Exception]
) -> None:
    store = _store_raising(error, now)
    with pytest.raises(raised) as got:
        await store.add_move(DIGEST, link(), kind, {})
    if raised is DBAPIError:
        assert not isinstance(got.value, IntegrityError)


def test_a_traveller_guest_sees_the_fight_without_the_referee_s_notes() -> None:
    row = game_row()
    assert "ruleset" not in guest_view(row, link(), portraits={})
    row.state["ruleset"] = "traveller"
    row.state["combat"] = {
        "round": 2,
        "why": SECRET_NOTE,
        "order": [{"id": "guard", "name": "Guard", "initiative": 1, "dex": 7, "first_round": 2}],
        "npcs": [
            {
                "id": "guard",
                "name": "Guard",
                "chars": {"full": {"STR": 7}, "lost": {}, "stunned": 0},
                "armour": 4,
                "attack_dm": 2,
                "weapon": SECRET_NOTE,
                "out": False,
            }
        ],
    }
    view = guest_view(row, link(), portraits={})
    assert view["ruleset"] == "traveller"
    assert SECRET_NOTE not in json.dumps(view)
    npc = view["combat"]["npcs"][0]
    assert npc["chars"]["full"] == {"STR": 7} and "armour" not in npc and "attack_dm" not in npc
    assert view["combat"]["order"][0] == {"id": "guard", "name": "Guard", "initiative": 1, "dex": 7}
    row.state["combat"] = None
    assert guest_view(row, link(), portraits={})["combat"] is None
