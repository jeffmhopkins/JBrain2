"""The save-point routes: the owner (or a debug token) lists, takes, reads, reverts to and
deletes a character's save points. A save point taken mid-game holds the seat's sheet, and a
revert is refused while a game holds the character."""

from __future__ import annotations

import copy
import itertools
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_snapshots
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.rpg.store import CampaignRow, CharacterRow, SeatedError, SnapshotRow, StoreError
from tests.unit.test_rpg_snapshots import tsheet

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
_AT = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


class Rpg:
    def __init__(self) -> None:
        self.rows = {7: CharacterRow(7, "Ash", tsheet(), {"drive": "x"}, None, _AT, "traveller")}
        self.snaps: dict[int, SnapshotRow] = {}
        self.logs: dict[int, list[Any]] = {3: [{"text": "a"}]}
        self.seat: tuple[int, dict[str, Any]] | None = None
        self.seated = False
        self.full = False
        self.ids = itertools.count(1)
        self.ctxs: list[SessionContext] = []

    async def character(self, ctx: SessionContext, number: int) -> CharacterRow | None:
        self.ctxs.append(ctx)
        return self.rows.get(number)

    async def campaigns(self, ctx: SessionContext) -> list[CampaignRow]:
        return [
            CampaignRow(3, "s", "Debts", "early", {}, (7,)),
            CampaignRow(4, "s", "X", "mid", {}, (8,)),
        ]

    async def campaign_log(self, ctx: SessionContext, campaign: int, character: int) -> Any:
        return copy.deepcopy(self.logs.get(campaign))

    async def seated_sheet(self, ctx: SessionContext, number: int) -> Any:
        return self.seat

    async def snapshots(self, ctx: SessionContext, character: int) -> list[SnapshotRow]:
        return sorted(
            (s for s in self.snaps.values() if s.character_id == character),
            key=lambda s: -s.id,
        )

    async def snapshot(self, ctx: SessionContext, character: int, number: int) -> Any:
        s = self.snaps.get(number)
        return s if s is not None and s.character_id == character else None

    async def add_snapshot(
        self, ctx: SessionContext, character: int, *, kind: str, label: str, **kw: Any
    ) -> int | None:
        if self.full:
            raise StoreError("A character keeps 100 save points of your own; delete one first.")
        row = self.rows.get(character)
        if row is None:
            return None
        n = next(self.ids)
        self.snaps[n] = SnapshotRow(
            n,
            character,
            kind,
            label,
            kind == "manual",
            kw.get("campaign_id"),
            kw.get("game_id"),
            row.name,
            copy.deepcopy(kw.get("sheet") or row.sheet),
            dict(row.story),
            row.portrait_key,
            {str(k): copy.deepcopy(v) for k, v in self.logs.items()},
            _AT,
        )
        return n

    async def delete_snapshot(self, ctx: SessionContext, character: int, number: int) -> bool:
        s = await self.snapshot(ctx, character, number)
        return s is not None and self.snaps.pop(number, None) is not None

    async def revert_character(
        self, ctx: SessionContext, character: int, number: int, *, label: str
    ) -> int | None:
        target = await self.snapshot(ctx, character, number)
        if target is None or character not in self.rows:
            return None
        if self.seated:
            raise SeatedError("That character is in a game that is still going.")
        saved = await self.add_snapshot(ctx, character, kind="revert", label=label)
        old = self.rows[character]
        self.rows[character] = CharacterRow(
            character,
            target.name,
            target.sheet,
            target.story,
            target.portrait_key,
            _AT,
            old.ruleset,
        )
        self.logs = {int(k): v for k, v in target.logs.items()}
        return saved


def _refuse() -> None:
    raise HTTPException(401)


def _app(*, owner: bool = True, debug: bool = True) -> tuple[TestClient, Rpg]:
    app = FastAPI()
    app.include_router(rpg_snapshots.router, prefix="/api")
    app.include_router(rpg_snapshots.debug_router, prefix="/api")
    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else _refuse
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else _refuse
    rpg = Rpg()
    app.state.rpg = rpg
    return TestClient(app), rpg


BASE = "/api/rpg/characters/7/snapshots"
DBASE = "/api/debug/rpg/characters/7/snapshots"


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("get", BASE),
        ("post", BASE),
        ("get", f"{BASE}/1"),
        ("post", f"{BASE}/1/revert"),
        ("delete", f"{BASE}/1"),
    ],
)
def test_every_save_point_route_is_the_owners(method: str, url: str) -> None:
    client, rpg = _app(owner=False)
    assert client.request(method, url, json={}).status_code == 401
    assert rpg.ctxs == []


@pytest.mark.parametrize(
    ("method", "url"),
    [("get", DBASE), ("post", DBASE), ("get", f"{DBASE}/1"), ("post", f"{DBASE}/1/revert")],
)
def test_the_debug_routes_need_a_debug_token(method: str, url: str) -> None:
    client, rpg = _app(debug=False)
    assert client.request(method, url, json={}).status_code == 401
    assert rpg.ctxs == []


def test_an_unwired_box_says_so() -> None:
    app = FastAPI()
    app.include_router(rpg_snapshots.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: OWNER
    assert TestClient(app).get(BASE).status_code == 503


@pytest.mark.parametrize(("base", "pid"), [(BASE, "o1"), (DBASE, "debug-console")])
def test_the_owner_takes_lists_and_reads_a_save_point(base: str, pid: str) -> None:
    client, rpg = _app()
    made = client.post(base, json={"label": "  Before   the heist "})
    assert made.status_code == 201
    got = made.json()
    assert got["kind"] == "manual" and got["pinned"] and got["label"] == "Before the heist"
    assert got["kind_words"] == "Saved by you"
    assert got["summary"]["credits"] == 1000 and got["summary"]["upp"] == "789A76"
    assert [s["id"] for s in client.get(base).json()] == [got["id"]]
    # Spend, then look back: the detail says what a revert would change.
    rpg.rows[7] = CharacterRow(7, "Ash", tsheet(credits=40), {}, None, _AT, "traveller")
    rpg.logs[3].append({"text": "b"})
    detail = client.get(f"{base}/{got['id']}").json()
    assert "Credits: Cr40 → Cr1,000" in detail["changes"]
    assert "Campaign log: the newest 1 line go" in detail["changes"]
    assert "# Ash" in detail["sheet_md"] and "Cr1,000" in detail["sheet_md"]
    assert {(c.principal_kind, c.principal_id) for c in rpg.ctxs} == {("owner", pid)}


def test_an_unnamed_save_point_is_called_saved() -> None:
    client, _ = _app()
    assert client.post(BASE, json={}).json()["label"] == "Saved"


def test_a_save_point_taken_mid_game_holds_the_seat_s_sheet() -> None:
    client, rpg = _app()
    rpg.seat = (12, tsheet(credits=77))
    got = client.post(BASE, json={"label": "Mid-game"}).json()
    assert got["summary"]["credits"] == 77 and got["game_id"] == 12


def test_a_full_set_of_the_owner_s_save_points_is_refused() -> None:
    client, rpg = _app()
    rpg.full = True
    got = client.post(BASE, json={"label": "One more"})
    assert got.status_code == 409 and "delete one" in got.json()["detail"]


def test_missing_characters_and_save_points_are_404s() -> None:
    client, _ = _app()
    assert client.get("/api/rpg/characters/9/snapshots").status_code == 404
    assert client.post("/api/rpg/characters/9/snapshots", json={}).status_code == 404
    assert client.get(f"{BASE}/5").status_code == 404
    assert client.post(f"{BASE}/5/revert").status_code == 404
    assert client.delete(f"{BASE}/5").status_code == 404
    assert client.post(BASE, json={"label": "x" * 201}).status_code == 422


@pytest.mark.parametrize("base", [BASE, DBASE])
def test_a_revert_puts_the_character_back_and_saves_what_it_replaced(base: str) -> None:
    client, rpg = _app()
    first = client.post(base, json={"label": "Rich"}).json()["id"]
    rpg.rows[7] = CharacterRow(7, "Ash", tsheet(credits=40), {}, None, _AT, "traveller")
    rpg.logs[3].append({"text": "b"})
    got = client.post(f"{base}/{first}/revert")
    assert got.status_code == 200
    body = got.json()
    assert body["character"]["sheet"]["lifepath"]["credits"] == 1000
    assert rpg.logs[3] == [{"text": "a"}]
    safety = rpg.snaps[body["saved_as"]]
    assert safety.kind == "revert" and safety.label == "Before going back to “Rich” (12 Dec 2026)"
    assert safety.sheet["lifepath"]["credits"] == 40
    # The revert undoes itself.
    client.post(f"{base}/{body['saved_as']}/revert")
    assert rpg.rows[7].sheet["lifepath"]["credits"] == 40


def test_a_revert_is_refused_while_a_game_holds_the_character() -> None:
    client, rpg = _app()
    first = client.post(BASE, json={}).json()["id"]
    rpg.seated = True
    got = client.post(f"{BASE}/{first}/revert")
    assert got.status_code == 409 and "still going" in got.json()["detail"]


def test_the_owner_deletes_a_save_point() -> None:
    client, rpg = _app()
    first = client.post(BASE, json={}).json()["id"]
    assert client.delete(f"{BASE}/{first}").status_code == 204
    assert client.get(BASE).json() == []
    assert client.delete(f"{BASE}/{first}").status_code == 404


def test_no_save_point_or_revert_while_dice_are_dealt() -> None:
    pending = {"roll": {"boards": [[1, 2, 3, 4, 5, 6]]}}
    client, rpg = _app()
    first = client.post(BASE, json={}).json()["id"]
    rpg.rows[7] = CharacterRow(7, "Ash", {**tsheet(), **pending}, {}, None, _AT, "traveller")
    for got in (client.post(BASE, json={}), client.post(f"{BASE}/{first}/revert")):
        assert got.status_code == 409 and "dice" in got.json()["detail"]
    assert len(rpg.snaps) == 1
    # Held dice are seen already, and never stop a save point.
    rpg.rows[7] = CharacterRow(7, "Ash", {**tsheet(), "held": {"faces": [3]}}, {}, None, _AT, "x")
    assert client.post(BASE, json={}).status_code == 201


def test_mid_game_a_save_point_is_compared_with_the_seat_s_sheet() -> None:
    client, rpg = _app()
    first = client.post(BASE, json={}).json()["id"]
    rpg.seat = (12, tsheet(credits=5))
    assert "Credits: Cr5 → Cr1,000" in client.get(f"{BASE}/{first}").json()["changes"]
