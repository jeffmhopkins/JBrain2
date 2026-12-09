"""The Traveller creation routes: the owner and a debug token start a Traveller, step it, pick
dice dealt to a step, and read it back; the boards never leave the box; a seated, missing or
other-ruleset character and a missing pack are refused. Invented rules only."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_characters, rpg_traveller_creation
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.rpg.store import CharacterRow, StoreError
from jbrain.rpg.traveller import pack as p
from tests.unit.test_rpg_campaign import Blobs, Kv
from tests.unit.test_traveller_creation import ORDER, pack_text

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
BASES = ["/api/rpg/traveller/characters", "/api/debug/rpg/traveller/characters"]
_AT = datetime(2026, 12, 9, tzinfo=UTC)


class Rpg:
    def __init__(self) -> None:
        self.rows: dict[int, CharacterRow] = {}
        self.seated: set[int] = set()

    async def add_character(
        self, ctx: SessionContext, *, sheet: dict[str, Any], story: dict[str, Any], ruleset: str
    ) -> int:
        number = len(self.rows) + 1
        self.rows[number] = CharacterRow(
            number, sheet["name"], json.loads(json.dumps(sheet)), story, None, _AT, ruleset
        )
        return number

    async def save_character(
        self, ctx: SessionContext, number: int, *, sheet: dict[str, Any]
    ) -> bool:
        if not sheet.get("name"):
            raise StoreError("A character's sheet needs a name.")
        row = self.rows[number]
        # Through JSON, as the jsonb column would hold it.
        self.rows[number] = CharacterRow(
            number, row.name, json.loads(json.dumps(sheet)), row.story, None, _AT, row.ruleset
        )
        return True

    async def character(self, ctx: SessionContext, number: int) -> CharacterRow | None:
        return self.rows.get(number)

    async def characters(self, ctx: SessionContext) -> list[CharacterRow]:
        return list(self.rows.values())

    async def character_seated(self, ctx: SessionContext, number: int) -> bool:
        return number in self.seated


def _refuse() -> None:
    raise HTTPException(401)


def _app(*, wired: bool = True, loaded: bool = True) -> tuple[TestClient, Rpg]:
    app = FastAPI()
    app.include_router(rpg_traveller_creation.router, prefix="/api")
    app.include_router(rpg_traveller_creation.debug_router, prefix="/api")
    app.include_router(rpg_characters.router, prefix="/api")
    app.dependency_overrides[owner_only] = lambda: OWNER
    app.dependency_overrides[current_debug_principal] = lambda: DEBUG
    store = Rpg()
    if wired:
        library = p.RulesLibrary(Blobs(), Kv())
        if loaded:
            ctx = SessionContext(principal_id="o1", principal_kind="owner")
            asyncio.run(library.add(ctx, pack_text()))
        app.state.rpg_rules = library
        app.state.rpg = store
    return TestClient(app), store


@pytest.mark.parametrize("base", BASES)
def test_start_step_pick_and_read(base: str) -> None:
    client, store = _app()
    made = client.post(base, json={"name": "Ash", "pack": "invented_rules"})
    assert made.status_code == 201, made.text
    number = made.json()["id"]
    assert made.json()["step"] == "characteristics" and store.rows[number].ruleset == "traveller"
    dealt = client.post(f"{base}/{number}/step", json={"action": "roll_characteristics"})
    assert dealt.status_code == 200 and dealt.json()["roll"]["dice"] == 12
    assert "boards" not in dealt.text
    assert "boards" in json.dumps(store.rows[number].sheet)  # kept on the box
    listed = client.get("/api/rpg/characters").json()
    assert "boards" not in json.dumps(listed) and listed[0]["ruleset"] == "traveller"
    shown: dict[str, Any] = {}
    for _ in range(11):
        shown = client.post(f"{base}/{number}/pick", json={"section": 0}).json()
    assert len(shown["roll"]["picked"]) == 11
    done = client.post(f"{base}/{number}/pick", json={"section": 5}).json()
    assert done["step"] == "assign" and len(done["dice"]) == 12 and done["roll"] is None
    order = client.post(
        f"{base}/{number}/step", json={"action": "assign", "args": {"order": ORDER}}
    )
    assert order.status_code == 200 and order.json()["step"] == "background"
    assert client.get(f"{base}/{number}").json()["lifepath"]["upp"]


@pytest.mark.parametrize("base", BASES)
def test_engine_dice_and_taking_dice_back(base: str) -> None:
    client, _ = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    client.post(f"{base}/{number}/step", json={"action": "roll_characteristics"})
    assert client.post(f"{base}/{number}/cancel").json()["roll"] is None
    assert client.post(f"{base}/{number}/cancel").status_code == 422
    rolled = client.post(
        f"{base}/{number}/step", json={"action": "roll_characteristics", "dice": "engine"}
    ).json()
    assert len(rolled["dice"]) == 12 and rolled["step"] == "assign"


def test_refusals_map_to_their_status() -> None:
    base = BASES[0]
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    assert client.post(f"{base}/{number}/step", json={"action": "survival"}).status_code == 422
    assert client.post(f"{base}/{number}/step", json={"action": "Bad!"}).status_code == 422
    assert client.post(f"{base}/{number}/pick", json={"section": 6}).status_code == 422
    assert client.post(f"{base}/{number}/pick", json={"section": 0}).status_code == 422
    too_many = {"action": "assign", "args": {str(i): i for i in range(20)}}
    assert client.post(f"{base}/{number}/step", json=too_many).status_code == 422
    assert client.get(f"{base}/99").status_code == 404
    assert client.post(base, json={"name": "Ash", "pack": "missing_rules"}).status_code == 409
    store.seated.add(number)
    assert client.post(f"{base}/{number}/cancel").status_code == 409
    store.seated.clear()
    row = store.rows[number]
    store.rows[number] = CharacterRow(number, "Ash", row.sheet, {}, None, _AT, "fitd")
    assert client.get(f"{base}/{number}").status_code == 409


def test_a_refused_step_on_the_last_pick_still_spends_the_roll() -> None:
    base = BASES[0]
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    client.post(f"{base}/{number}/step", json={"action": "roll_characteristics"})
    sheet = store.rows[number].sheet
    # As if the step had become wrong between dealing and the last pick.
    sheet["roll"]["boards"] = sheet["roll"]["boards"][:1]
    sheet["roll"]["action"] = "survival"
    assert client.post(f"{base}/{number}/pick", json={"section": 0}).status_code == 422
    assert store.rows[number].sheet["roll"] is None


def test_an_unwired_box_or_a_pack_gone_is_refused() -> None:
    client, _ = _app(wired=False)
    assert client.post(BASES[0], json={"name": "Ash", "pack": "invented_rules"}).status_code == 503
    client, store = _app(loaded=False)
    assert client.post(BASES[0], json={"name": "Ash", "pack": "invented_rules"}).status_code == 409
