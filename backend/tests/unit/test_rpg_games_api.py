"""The game routes: owner-only, mirrored for a debug token, with a stale decision a 409, a
refused move a 422 and no game a 404 (SCIFI_RPG_PLAN §11). These are a security path, so
every route is tested for its scope check."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_games
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.rpg.runner import Answer, GameError, NotFoundError
from jbrain.rpg.store import GameRow
from jbrain.rpg.table import NARRATION_MAX, StalePendingError, TableError
from jbrain.rpg.tuning import Tuning

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
AT = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def row(seats: list[dict[str, Any]] | None = None) -> GameRow:
    return GameRow(
        3,
        7,
        "starter",
        "The Lantern job",
        "waiting",
        1,
        {"seats": seats or [{"seat": "s1", "kind": "persona"}], "pending": None},
        AT,
        [{"t": "narration", "seat": "gm", "text": "Dust."}, {"t": "end", "summary": "x"}],
    )


class Store:
    def __init__(self) -> None:
        self.seen: list[tuple[str, SessionContext]] = []
        self.owner_seat = False
        self.tuned = Tuning({}, {})

    async def tuning(self, ctx: SessionContext) -> Tuning:
        self.seen.append(("tuning", ctx))
        return self.tuned

    async def set_tuning(self, ctx: SessionContext, tuning: Tuning) -> None:
        self.seen.append(("set_tuning", ctx))
        self.tuned = tuning

    async def game(self, ctx: SessionContext, number: int) -> GameRow | None:
        self.seen.append(("game", ctx))
        if number != 3:
            return None
        return row([{"seat": "s1", "kind": "owner"}] if self.owner_seat else None)

    async def games(self, ctx: SessionContext, campaign: int) -> list[GameRow]:
        self.seen.append((f"games {campaign}", ctx))
        return [row()]

    async def all_games(self, ctx: SessionContext) -> list[GameRow]:
        self.seen.append(("all", ctx))
        return [row()]


class Runner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, SessionContext, Any]] = []
        self.raise_: Exception | None = None
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.full = False

    def _go(self, name: str, ctx: SessionContext, *args: Any) -> None:
        self.calls.append((name, ctx, args))
        if self.raise_ is not None:
            raise self.raise_

    async def create_game(self, ctx: SessionContext, campaign: int, **kw: Any) -> int:
        self._go("create", ctx, campaign, kw)
        return 3

    async def start(self, ctx: SessionContext, game: int) -> str:
        self._go("start", ctx, game)
        return "playing"

    async def resume(self, ctx: SessionContext, game: int) -> str:
        self._go("resume", ctx, game)
        return "playing"

    async def pause(self, ctx: SessionContext, game: int) -> str:
        self._go("pause", ctx, game)
        return "paused"

    async def move(self, ctx: SessionContext, game: int, pending: str, text: str) -> None:
        self._go("move", ctx, game, pending, text)

    async def say(self, ctx: SessionContext, game: int, pending: str, text: str) -> None:
        self._go("say", ctx, game, pending, text)

    async def talk(self, ctx: SessionContext, game: int, text: str, to: str) -> None:
        self._go("talk", ctx, game, text, to)

    async def choose(self, ctx: SessionContext, game: int, pending: str, **kw: Any) -> str:
        self._go("choose", ctx, game, pending, kw)
        return "pick"

    async def pick(self, ctx: SessionContext, game: int, pending: str, section: int) -> dict:
        self._go("pick", ctx, game, pending, section)
        return {"face": 4, "faces": [1, 2, 3, 4, 5, 6], "done": False}

    async def ask(self, ctx: SessionContext, game: int, text: str) -> Answer:
        self._go("ask", ctx, game, text)
        return Answer("It costs 2 stress.", retracted=True)

    async def help(self, ctx: SessionContext, game: int, pending: str, help_: bool) -> str:
        self._go("help", ctx, game, pending, help_)
        return "rolled"

    async def end(self, ctx: SessionContext, game: int, summary: str = "") -> None:
        self._go("end", ctx, game, summary)

    async def shop(
        self, ctx: SessionContext, game: int, seat: str, change: str, what: str, qty: int
    ) -> dict[str, Any]:
        self._go("shop", ctx, game, seat, change, what, qty)
        return {"change": change, "item": what, "qty": qty}

    async def take(self, ctx: SessionContext, game: int, seat: str) -> None:
        self._go("take", ctx, game, seat)

    async def hand(self, ctx: SessionContext, game: int, seat: str, persona: str) -> None:
        self._go("hand", ctx, game, seat, persona)

    async def delete(self, ctx: SessionContext, game: int) -> bool:
        self._go("delete", ctx, game)
        return game == 3

    def can_watch(self, game: int) -> bool:
        return not self.full

    def watch(self, game: int) -> asyncio.Queue[dict[str, Any]] | None:
        return None if self.full else self.queue

    def unwatch(self, game: int, queue: Any) -> None:
        self.calls.append(("unwatch", SessionContext(), (game,)))


def app_with(
    runner: Runner | None, store: Store | None, *, owner: bool = True, debug: bool = True
) -> FastAPI:
    app = FastAPI()
    app.include_router(rpg_games.router, prefix="/api")
    app.include_router(rpg_games.debug_router, prefix="/api")
    if runner is not None:
        app.state.rpg_runner = runner
    if store is not None:
        app.state.rpg = store

    def deny() -> PrincipalInfo:
        raise HTTPException(403, "no")

    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else deny
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else deny
    return app


ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/personas", None),
    ("GET", "/games", None),
    ("POST", "/games", {"campaign_id": 7, "kind": "starter", "title": "x", "seats": []}),
    ("GET", "/games/3", None),
    ("POST", "/games/3/start", None),
    ("POST", "/games/3/resume", None),
    ("POST", "/games/3/pause", None),
    ("POST", "/games/3/move", {"pending_id": "p", "text": "I fly."}),
    ("POST", "/games/3/say", {"pending_id": "p", "text": "“Hold on.”"}),
    ("POST", "/games/3/talk", {"text": "Do we take it?", "to": "ai"}),
    ("POST", "/games/3/roll/choose", {"pending_id": "p"}),
    ("POST", "/games/3/roll/pick", {"pending_id": "p", "section": 2}),
    ("POST", "/games/3/help", {"pending_id": "p", "help": True}),
    ("POST", "/games/3/ask", {"text": "What does a push cost?"}),
    ("POST", "/games/3/end", {"summary": "done"}),
    ("POST", "/games/3/shop", {"seat": "s2", "change": "buy", "what": "weapons:dart_pistol"}),
    ("POST", "/games/3/seats/s1/take", None),
    ("POST", "/games/3/seats/s1/hand", {"persona": "jerv"}),
    ("DELETE", "/games/3", None),
]


@pytest.mark.parametrize(("method", "path", "body"), [*ROUTES, ("GET", "/games/3/stream", None)])
def test_every_route_refuses_anyone_but_the_owner_or_a_debug_token(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    client = TestClient(app_with(Runner(), Store(), owner=False, debug=False))
    assert client.request(method, f"/api/rpg{path}", json=body).status_code == 403
    assert client.request(method, f"/api/debug/rpg{path}", json=body).status_code == 403


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_runs_as_the_owner_and_as_the_debug_console(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    runner, store = Runner(), Store()
    client = TestClient(app_with(runner, store))
    for prefix, principal in (("/api/rpg", "o1"), ("/api/debug/rpg", "debug-console")):
        got = client.request(method, f"{prefix}{path}", json=body)
        assert got.status_code < 300, (prefix, path, got.text)
        ctxs = [c[1] for c in runner.calls if c[0] != "unwatch"] + [s[1] for s in store.seen]
        if path != "/personas":
            assert ctxs and ctxs[-1].principal_id == principal, (prefix, path)
        runner.calls.clear()
        store.seen.clear()


def test_a_side_question_answers_and_says_whether_the_gm_took_back_its_words() -> None:
    client = TestClient(app_with(Runner(), Store()))
    got = client.post("/api/rpg/games/3/ask", json={"text": "Did I swing first?"})
    assert got.json() == {"answer": "It costs 2 stress.", "retracted": True, "thinking": ""}


def test_the_routes_carry_the_owner_s_choices_through() -> None:
    runner = Runner()
    client = TestClient(app_with(runner, Store()))
    client.post(
        "/api/rpg/games",
        json={
            "campaign_id": 7,
            "kind": "starter",
            "title": "x",
            "gm_persona": "jerv",
            "seats": [{"seat": "s1", "kind": "owner", "character_id": 1}],
        },
    )
    assert runner.calls[-1][2][1]["seats"] == [{"seat": "s1", "kind": "owner", "character_id": 1}]
    got = client.post(
        "/api/rpg/games/3/roll/choose",
        json={"pending_id": "p", "push": True, "trade": "effect", "help": "s2"},
    )
    assert got.json() == {"result": "pick"}
    assert runner.calls[-1][2][2] == {
        "push": True,
        "bargain": False,
        "trade": "effect",
        "help_from": "s2",
        "resist": None,
    }
    assert (
        client.post(
            "/api/rpg/games/3/roll/choose", json={"pending_id": "p", "trade": "x"}
        ).status_code
        == 422
    )
    assert (
        client.post("/api/rpg/games/3/roll/pick", json={"pending_id": "p", "section": 2}).json()[
            "face"
        ]
        == 4
    )
    assert client.post("/api/rpg/games/3/seats/s9/take").status_code == 422
    assert client.get("/api/rpg/games?campaign_id=7").status_code == 200
    detail = client.get("/api/rpg/games/3?after=0").json()
    assert detail["offset"] == 1 and detail["transcript"] == [{"t": "end", "summary": "x"}]
    assert client.get("/api/rpg/games/4").status_code == 404
    assert client.delete("/api/rpg/games/4").status_code == 404
    rows = client.get("/api/rpg/personas").json()
    assert rows[0] == {"name": "game_master", "label": "Vesper", "roles": ["gm"]}
    assert {"name": "crew", "label": "The character itself", "roles": ["player"]} in rows


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (StalePendingError("old"), 409),
        (NotFoundError("gone"), 404),
        (GameError("no"), 422),
        (TableError("rule"), 422),
    ],
)
def test_the_game_s_refusals_map_to_http(error: Exception, status: int) -> None:
    runner = Runner()
    runner.raise_ = error
    client = TestClient(app_with(runner, Store()))
    got = client.post("/api/rpg/games/3/move", json={"pending_id": "p", "text": "x"})
    assert got.status_code == status and got.json()["detail"] == str(error)


def test_no_runner_or_store_is_a_503() -> None:
    client = TestClient(app_with(None, None))
    assert client.get("/api/rpg/games").status_code == 503
    assert client.post("/api/rpg/games/3/start").status_code == 503
    assert client.get("/api/rpg/games/3/stream").status_code == 503


def test_a_headless_run_refuses_an_owner_seat() -> None:
    runner, store = Runner(), Store()
    client = TestClient(app_with(runner, store))
    assert client.post("/api/debug/rpg/games/3/run").json() == {"status": "playing"}
    assert runner.calls[-1][1].principal_id == "debug-console"
    store.owner_seat = True
    assert client.post("/api/debug/rpg/games/3/run").status_code == 422
    assert client.post("/api/debug/rpg/games/4/run").status_code == 404
    assert (
        TestClient(app_with(runner, store, debug=False))
        .post("/api/debug/rpg/games/3/run")
        .status_code
        == 403
    )


class _Request:
    def __init__(self, app: FastAPI, polls: int) -> None:
        self.app = app
        self._polls = polls

    async def is_disconnected(self) -> bool:
        self._polls -= 1
        return self._polls < 0


async def _read(response: Any) -> list[dict[str, Any]]:
    out = []
    async for chunk in response.body_iterator:
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        if text.startswith("data: "):
            out.append(json.loads(text[6:]))
    return out


async def test_the_stream_sends_the_tail_then_new_entries_once() -> None:
    runner, store = Runner(), Store()
    app = app_with(runner, store)
    await runner.queue.put({"index": 0, "entry": {"t": "narration"}})
    await runner.queue.put({"index": 2, "entry": {"t": "speech"}})
    await runner.queue.put({"state": {"pending": None}, "status": "playing"})
    events = await _read(await rpg_games._stream(_Request(app, 3), SessionContext(), 3, 0))  # type: ignore[arg-type]
    assert events[0] == {"index": 1, "entry": {"t": "end", "summary": "x"}}
    assert events[1]["status"] == "waiting"
    assert events[2:] == [
        {"index": 2, "entry": {"t": "speech"}},
        {"state": {"pending": None}, "status": "playing"},
    ]
    assert runner.calls[-1][0] == "unwatch"
    with pytest.raises(HTTPException) as gone:
        await rpg_games._stream(_Request(app, 1), SessionContext(), 4, 0)  # type: ignore[arg-type]
    assert gone.value.status_code == 404
    runner.full = True
    with pytest.raises(HTTPException) as crowded:
        await rpg_games._stream(_Request(app, 1), SessionContext(), 3, 0)  # type: ignore[arg-type]
    assert crowded.value.status_code == 429


async def test_the_stream_keeps_an_idle_connection_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rpg_games, "_KEEPALIVE", 0.01)
    runner, store = Runner(), Store()
    response = await rpg_games._stream(_Request(app_with(runner, store), 1), SessionContext(), 3, 1)  # type: ignore[arg-type]
    chunks = [c async for c in response.body_iterator]
    assert b": keepalive\n\n" in chunks


async def test_a_stream_ends_at_its_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rpg_games, "_STREAM_SECONDS", 0)
    runner, store = Runner(), Store()
    request: Any = _Request(app_with(runner, store), 99)
    response = await rpg_games._stream(request, SessionContext(), 3, 1)
    chunks = [c async for c in response.body_iterator]
    assert len(chunks) == 1 and runner.calls[-1][0] == "unwatch"


def test_a_store_refusal_is_a_422() -> None:
    from jbrain.rpg.store import StoreError

    runner = Runner()
    runner.raise_ = StoreError("bad")
    client = TestClient(app_with(runner, Store()))
    assert client.post("/api/rpg/games/3/start").status_code == 422


async def test_a_stream_that_loses_its_place_says_so() -> None:
    runner, store = Runner(), Store()
    request: Any = _Request(app_with(runner, store), 1)
    response = await rpg_games._stream(request, SessionContext(), 3, 1)
    runner.full = True
    assert await _read(response) == [{"error": "too many streams"}]


TUNING_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/tuning", None),
    ("PUT", "/tuning/prompts/gm", {"text": "You are the GM. " * 5}),
    ("DELETE", "/tuning/prompts/gm", None),
    ("PUT", "/tuning/caps", {"caps": {"narration_max": 300}}),
    ("PUT", "/tuning/efforts", {"efforts": {"gm": "low"}}),
    ("DELETE", "/tuning", None),
]


@pytest.mark.parametrize(("method", "path", "body"), TUNING_ROUTES)
def test_tuning_is_the_debug_token_s_alone(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    """A security path: no owner twin, and refused without a debug token."""
    store = Store()
    client = TestClient(app_with(Runner(), store, debug=False))
    assert client.request(method, f"/api/debug/rpg{path}", json=body).status_code == 403
    assert client.request(method, f"/api/rpg{path}", json=body).status_code in (404, 405)
    assert store.seen == []
    ok = TestClient(app_with(Runner(), store)).request(method, f"/api/debug/rpg{path}", json=body)
    assert ok.status_code == 200, ok.text
    assert {c.principal_id for _, c in store.seen} == {"debug-console"}


def test_a_prompt_override_round_trips_and_resets() -> None:
    store = Store()
    client = TestClient(app_with(Runner(), store))
    got = client.get("/api/debug/rpg/tuning").json()
    assert set(got["prompts"]) == {
        "gm",
        "player",
        "ask",
        "traveller_ask",
        "referee",
        "traveller",
        "table_talk",
    }
    assert got["prompts"]["gm"]["override"] is None
    assert got["prompts"]["gm"]["default_version"].startswith("rpg-gm-")
    assert got["caps"]["narration_max"]["default"] == NARRATION_MAX
    body = "You run the table in short beats. " * 3
    put = client.put("/api/debug/rpg/tuning/prompts/player", json={"text": body}).json()
    assert put["prompts"]["player"]["override"] == body.strip()
    assert store.tuned.prompts == {"player": body.strip()}
    capped = client.put("/api/debug/rpg/tuning/caps", json={"caps": {"speech_max": 200}}).json()
    assert capped["caps"]["speech_max"]["override"] == 200
    assert store.tuned.prompts == {"player": body.strip()}
    cleared = client.put("/api/debug/rpg/tuning/caps", json={"caps": {"speech_max": None}})
    assert cleared.json()["caps"]["speech_max"]["override"] is None
    client.delete("/api/debug/rpg/tuning/prompts/player")
    assert store.tuned == Tuning({}, {})
    client.put("/api/debug/rpg/tuning/prompts/gm", json={"text": body})
    client.put("/api/debug/rpg/tuning/caps", json={"caps": {"narration_max": 300}})
    assert client.delete("/api/debug/rpg/tuning").status_code == 200
    assert store.tuned == Tuning({}, {})


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "/tuning/prompts/intake", {"text": "x" * 100}),
        ("PUT", "/tuning/prompts/gm", {"text": "too short"}),
        ("DELETE", "/tuning/prompts/intake", None),
        ("PUT", "/tuning/caps", {"caps": {"narration_max": 50}}),
        ("PUT", "/tuning/caps", {"caps": {"narration_max": 99999}}),
        ("PUT", "/tuning/caps", {"caps": {"turn_cap": 100}}),
        ("PUT", "/tuning/caps", {"caps": {"turn_cap": None}}),
        ("PUT", "/tuning/efforts", {"efforts": {"gm": "max"}}),
        ("PUT", "/tuning/efforts", {"efforts": {"intake": "low"}}),
        ("PUT", "/tuning/efforts", {"efforts": {"intake": None}}),
    ],
)
def test_a_bad_override_is_a_422_and_changes_nothing(
    method: str, path: str, body: dict[str, Any] | None
) -> None:
    store = Store()
    client = TestClient(app_with(Runner(), store))
    assert client.request(method, f"/api/debug/rpg{path}", json=body).status_code == 422
    assert store.tuned == Tuning({}, {})
    assert "set_tuning" not in [name for name, _ in store.seen]


def test_how_hard_each_call_thinks_is_tuned_and_kept_beside_the_prompts() -> None:
    store = Store()
    client = TestClient(app_with(Runner(), store))
    got = client.get("/api/debug/rpg/tuning").json()["efforts"]
    assert {n: e["default"] for n, e in got.items()} == {
        "gm": "medium",
        "seat": "low",
        "ask": "low",
        "talk": "low",
    }
    assert got["gm"]["levels"] == ["none", "low", "medium", "high"]
    put = client.put("/api/debug/rpg/tuning/efforts", json={"efforts": {"gm": "high"}}).json()
    assert put["efforts"]["gm"]["override"] == "high" and store.tuned.effort("gm") == "high"
    body = "You run the table in short beats. " * 3
    client.put("/api/debug/rpg/tuning/prompts/gm", json={"text": body})
    client.put("/api/debug/rpg/tuning/caps", json={"caps": {"narration_max": 300}})
    client.delete("/api/debug/rpg/tuning/prompts/gm")
    assert store.tuned.efforts == {"gm": "high"}
    client.put("/api/debug/rpg/tuning/efforts", json={"efforts": {"gm": None}})
    assert store.tuned.effort("gm") == "medium" and store.tuned.effort("seat") == "low"


def test_table_talk_names_who_answers_and_refuses_anyone_else() -> None:
    runner = Runner()
    client = TestClient(app_with(runner, Store()))
    assert client.post("/api/rpg/games/3/talk", json={"text": "Plan?"}).status_code == 202
    assert runner.calls[-1][2] == (3, "Plan?", "everyone")
    got = client.post("/api/rpg/games/3/talk", json={"text": "x", "to": "the moon"})
    assert got.status_code == 422


@pytest.mark.parametrize("prefix", ["/api/rpg", "/api/debug/rpg"])
def test_the_owner_shows_thinking_and_sets_each_level_from_the_app(prefix: str) -> None:
    store = Store()
    client = TestClient(app_with(Runner(), store))
    got = client.get(f"{prefix}/thinking").json()
    assert got["show"] is False and got["efforts"]["gm"]["default"] == "medium"
    put = client.put(f"{prefix}/thinking", json={"show": True, "efforts": {"seat": "none"}})
    assert put.json()["show"] is True and put.json()["efforts"]["seat"]["override"] == "none"
    assert store.tuned.show_thinking and store.tuned.effort("seat") == "none"
    client.put(f"{prefix}/thinking", json={"efforts": {"seat": None}})
    assert store.tuned.show_thinking and store.tuned.efforts == {}
    for bad in ({"efforts": {"seat": "max"}}, {"efforts": {"intake": "low"}}, {"show": "yes"}):
        assert client.put(f"{prefix}/thinking", json=bad).status_code == 422
    assert store.tuned.show_thinking and store.tuned.efforts == {}


def test_thinking_needs_the_owner_or_a_debug_token() -> None:
    client = TestClient(app_with(Runner(), Store(), debug=False))
    assert client.get("/api/debug/rpg/thinking").status_code == 403


def test_a_shop_buy_reaches_the_runner_and_a_bad_one_is_refused() -> None:
    runner = Runner()
    client = TestClient(app_with(runner, Store()))
    body = {"seat": "s2", "change": "buy", "what": "weapons:dart_pistol", "qty": 2}
    got = client.post("/api/rpg/games/3/shop", json=body)
    assert got.status_code == 200 and got.json()["qty"] == 2
    assert runner.calls[-1][0] == "shop" and runner.calls[-1][2] == (
        3, "s2", "buy", "weapons:dart_pistol", 2,
    )  # fmt: skip
    for bad in ({**body, "change": "steal"}, {**body, "seat": "gm"}, {**body, "qty": 0}):
        assert client.post("/api/rpg/games/3/shop", json=bad).status_code == 422
    runner.raise_ = TableError("No shop is open in this game.")
    assert client.post("/api/rpg/games/3/shop", json=body).status_code == 422
