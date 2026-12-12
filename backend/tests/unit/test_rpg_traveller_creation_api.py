"""The Traveller creation routes: the owner and a debug token start a Traveller, step it, pick
dice dealt to a step, and read it back; the boards never leave the box; a seated, missing or
other-ruleset character and a missing pack are refused. Invented rules only."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_characters, rpg_traveller_creation
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.llm.errors import LlmError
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
        self.writes = 0
        self.snaps: list[Any] = []

    async def latest_snapshot(self, ctx: SessionContext, character: int) -> Any:
        mine = [s for s in self.snaps if s.character_id == character]
        return mine[-1] if mine else None

    async def add_snapshot(
        self, ctx: SessionContext, character: int, *, kind: str, label: str, **kw: Any
    ) -> int:
        self.snaps.append(
            SimpleNamespace(
                character_id=character,
                kind=kind,
                label=label,
                game_id=kw.get("game_id"),
                sheet=copy.deepcopy(self.rows[character].sheet),
                created_at=datetime.now(UTC),
            )
        )
        return len(self.snaps)

    def _now(self) -> datetime:
        self.writes += 1
        return _AT + timedelta(seconds=self.writes)

    async def add_character(
        self, ctx: SessionContext, *, sheet: dict[str, Any], story: dict[str, Any], ruleset: str
    ) -> int:
        number = len(self.rows) + 1
        self.rows[number] = CharacterRow(
            number, sheet["name"], json.loads(json.dumps(sheet)), story, None, self._now(), ruleset
        )
        return number

    async def save_character(
        self,
        ctx: SessionContext,
        number: int,
        *,
        sheet: dict[str, Any] | None = None,
        story: dict[str, Any] | None = None,
        seen: datetime,
    ) -> bool:
        if sheet is not None and not sheet.get("name"):
            raise StoreError("A character's sheet needs a name.")
        row = self.rows[number]
        if row.updated_at != seen:
            return False
        # Through JSON, as the jsonb column would hold it.
        self.rows[number] = CharacterRow(
            number,
            row.name,
            json.loads(json.dumps(row.sheet if sheet is None else sheet)),
            row.story if story is None else json.loads(json.dumps(story)),
            None,
            self._now(),
            row.ruleset,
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
    read = client.get(f"{base}/{number}").json()
    assert read["lifepath"]["upp"] and read["term_heads"] == {}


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
    assert client.post(base, json={"name": "Ash", "pack": "missing_rules"}).status_code == 422
    store.seated.add(number)
    assert client.post(f"{base}/{number}/cancel").status_code == 409
    store.seated.clear()
    row = store.rows[number]
    store.rows[number] = CharacterRow(number, "Ash", row.sheet, {}, None, _AT, "fitd")
    assert client.get(f"{base}/{number}").status_code == 409


def test_a_refused_step_on_the_last_pick_keeps_the_dice_seen() -> None:
    base = BASES[0]
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    client.post(f"{base}/{number}/step", json={"action": "roll_characteristics"})
    sheet = store.rows[number].sheet
    # As if the step had become wrong between dealing and the last pick.
    sheet["roll"]["boards"] = sheet["roll"]["boards"][:2]
    sheet["roll"]["action"] = "survival"
    client.post(f"{base}/{number}/pick", json={"section": 0})
    assert client.post(f"{base}/{number}/pick", json={"section": 0}).status_code == 422
    kept = store.rows[number].sheet
    assert kept["roll"] is None and kept["held"]["action"] == "survival"
    assert len(kept["held"]["faces"]) == 2


def test_a_change_that_raced_another_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    base = BASES[0]
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    client.post(f"{base}/{number}/step", json={"action": "roll_characteristics"})
    read = store.character

    async def then_another_writes(ctx: SessionContext, n: int) -> CharacterRow | None:
        row = await read(ctx, n)
        assert row is not None
        await store.save_character(ctx, n, sheet=dict(row.sheet), seen=row.updated_at)
        return row

    monkeypatch.setattr(store, "character", then_another_writes)
    assert client.post(f"{base}/{number}/cancel").status_code == 409
    monkeypatch.undo()
    assert store.rows[number].sheet["roll"] is not None  # the take-back did not land


def test_an_unwired_box_or_a_pack_gone_is_refused() -> None:
    client, _ = _app(wired=False)
    assert client.post(BASES[0], json={"name": "Ash", "pack": "invented_rules"}).status_code == 503
    client, store = _app(loaded=False)
    assert client.post(BASES[0], json={"name": "Ash", "pack": "invented_rules"}).status_code == 422


class _Llm:
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.calls = 0

    async def converse(self, task: str, **_: Any) -> Any:
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return SimpleNamespace(text=self.reply)


def _finished(store: Rpg, number: int) -> None:
    row = store.rows[number]
    sheet = json.loads(json.dumps(row.sheet))
    sheet["lifepath"]["step"] = "done"
    store.rows[number] = CharacterRow(
        number, row.name, sheet, row.story, None, row.updated_at, row.ruleset
    )


@pytest.mark.parametrize("base", BASES)
def test_a_history_is_drafted_when_done_and_saved_as_kept_or_edited(base: str) -> None:
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    llm = _Llm("Ash grew up on a station.")
    client.app.state.llm_router = llm  # type: ignore[attr-defined]
    early = client.post(f"{base}/{number}/history/draft")
    assert early.status_code == 409 and llm.calls == 0
    _finished(store, number)
    drafted = client.post(f"{base}/{number}/history/draft")
    assert drafted.status_code == 200 and drafted.json() == {"draft": "Ash grew up on a station."}
    assert "history" not in store.rows[number].story  # a draft is only offered
    saved = client.put(f"{base}/{number}/history", json={"text": " Edited by hand. "})
    assert saved.status_code == 200 and saved.json()["history"] == "Edited by hand."
    assert store.rows[number].story["history"] == "Edited by hand."
    assert client.get(f"{base}/{number}").json()["history"] == "Edited by hand."
    cleared = client.put(f"{base}/{number}/history", json={"text": ""})
    assert cleared.json()["history"] is None and "history" not in store.rows[number].story


@pytest.mark.parametrize("base", BASES)
def test_a_history_without_a_model_or_too_long_is_refused(base: str) -> None:
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    _finished(store, number)
    assert client.post(f"{base}/{number}/history/draft").status_code == 503
    client.app.state.llm_router = _Llm(LlmError("down"))  # type: ignore[attr-defined]
    assert client.post(f"{base}/{number}/history/draft").status_code == 503
    long = client.put(f"{base}/{number}/history", json={"text": "x" * 1501})
    assert long.status_code == 422
    assert client.put(f"{base}/9/history", json={"text": "Hi."}).status_code == 404
    store.seated.add(number)
    seated = client.put(f"{base}/{number}/history", json={"text": "Mid-game."})
    assert seated.status_code == 409 and "history" not in store.rows[number].story


def test_a_history_saved_over_a_change_meanwhile_is_refused() -> None:
    client, store = _app()
    base = BASES[0]
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    real = store.save_character

    async def raced(*args: Any, **kw: Any) -> bool:
        return await real(*args, **{**kw, "seen": _AT})

    store.save_character = raced  # type: ignore[method-assign]
    stale = client.put(f"{base}/{number}/history", json={"text": "Too late."})
    assert stale.status_code == 409 and "history" not in store.rows[number].story


@pytest.mark.parametrize("base", BASES)
def test_a_travellers_appearance_is_kept_and_changes_mid_game(base: str) -> None:
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    store.seated.add(number)
    # Unlike the history, a look changes in play (a wound, a new coat): seated is fine.
    saved = client.put(f"{base}/{number}/appearance", json={"text": " Scar over one eye. "})
    assert saved.status_code == 200 and saved.json()["appearance"] == "Scar over one eye."
    assert store.rows[number].story["look"] == "Scar over one eye."
    assert client.get(f"{base}/{number}").json()["appearance"] == "Scar over one eye."
    cleared = client.put(f"{base}/{number}/appearance", json={"text": ""})
    assert cleared.json()["appearance"] is None and "look" not in store.rows[number].story
    assert client.put(f"{base}/{number}/appearance", json={"text": "x" * 401}).status_code == 422
    assert client.put(f"{base}/9/appearance", json={"text": "Hi."}).status_code == 404
    # What the referee marked in play shows beside it.
    store.rows[number].sheet["marks"] = "Soot on the collar."
    assert client.get(f"{base}/{number}").json()["marks"] == "Soot on the collar."


@pytest.mark.parametrize("base", BASES)
def test_a_term_note_and_appearance_are_drafted_from_the_saved_history(base: str) -> None:
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    seen: list[str] = []

    class Llm:
        async def converse(self, task: str, **kw: Any) -> Any:
            seen.append(kw["system"] + kw["messages"][0].text)
            return SimpleNamespace(text="Drafted.")

    client.app.state.llm_router = Llm()  # type: ignore[attr-defined]
    early = client.post(f"{base}/{number}/appearance/draft")
    assert early.status_code == 409  # no characteristics yet
    assert client.post(f"{base}/{number}/notes/1/draft").json() == {"draft": "Drafted."}
    idea = client.post(f"{base}/{number}/notes/1/draft", json={"idea": "Ran from home."})
    assert idea.json() == {"draft": "Drafted."} and "Ran from home." in seen[-1]
    long = client.post(f"{base}/{number}/notes/1/draft", json={"idea": "x" * 1501})
    assert long.status_code == 422
    assert client.post(f"{base}/{number}/notes/2/draft").status_code == 409
    assert client.post(f"{base}/{number}/notes/0/draft").status_code == 422
    assert client.post(f"{base}/{number}/associates/0/draft").status_code == 409  # none yet
    assert client.post(f"{base}/{number}/associates/-1/draft").status_code == 422
    client.post(f"{base}/{number}/step", json={"action": "roll_characteristics", "dice": "engine"})
    client.post(f"{base}/{number}/step", json={"action": "assign", "args": {"order": ORDER}})
    row = store.rows[number]
    store.rows[number] = CharacterRow(
        number,
        row.name,
        row.sheet,
        {"history": "Raised on Tamsin's station."},
        None,
        row.updated_at,
        row.ruleset,
    )
    assert client.post(f"{base}/{number}/appearance/draft").json() == {"draft": "Drafted."}
    assert "Raised on Tamsin's station." in seen[-1]
    assert "history" in store.rows[number].story and "look" not in store.rows[number].story


@pytest.mark.parametrize("base", BASES)
def test_a_traveller_has_no_portrait_until_one_is_uploaded(base: str) -> None:
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    assert client.get(f"{base}/{number}").json()["portrait_url"] is None
    key = "ab" * 32
    store.rows[number] = dataclasses.replace(store.rows[number], portrait_key=key)
    shown = client.get(f"{base}/{number}").json()["portrait_url"]
    assert shown == f"/api/rpg/characters/{number}/portrait?v={key[:12]}"


@pytest.mark.parametrize("base", BASES)
def test_a_personality_is_drafted_saved_and_kept_for_a_game_under_way(base: str) -> None:
    client, store = _app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    seen: list[str] = []

    class Llm:
        async def converse(self, task: str, **kw: Any) -> Any:
            seen.append(kw["system"] + kw["messages"][0].text)
            return SimpleNamespace(text="Wry and wary.")

    client.app.state.llm_router = Llm()  # type: ignore[attr-defined]
    early = client.post(f"{base}/{number}/personality/draft")
    assert early.status_code == 409 and seen == []  # no characteristics yet
    client.post(f"{base}/{number}/step", json={"action": "roll_characteristics", "dice": "engine"})
    client.post(f"{base}/{number}/step", json={"action": "assign", "args": {"order": ORDER}})
    store.rows[number].story["look"] = "Shaved head."
    drafted = client.post(f"{base}/{number}/personality/draft", json={"idea": "a gambler"})
    assert drafted.json() == {"draft": "Wry and wary."}
    assert "a gambler" in seen[-1] and "Shaved head." in seen[-1]
    assert "personality" not in store.rows[number].story  # a draft is only offered
    saved = client.put(f"{base}/{number}/personality", json={"text": " Wry. "})
    assert saved.status_code == 200 and saved.json()["personality"] == "Wry."
    assert client.get(f"{base}/{number}").json()["personality"] == "Wry."
    long = client.put(f"{base}/{number}/personality", json={"text": "x" * 601})
    assert long.status_code == 422
    store.seated.add(number)
    seated = client.put(f"{base}/{number}/personality", json={"text": "Changed."})
    assert seated.status_code == 409 and store.rows[number].story["personality"] == "Wry."


def _gear_app() -> tuple[TestClient, Rpg]:
    import yaml

    from tests.unit.test_traveller_inventory import GEAR

    client, store = _app(loaded=False)
    raw = yaml.safe_load(pack_text())
    raw.update(GEAR)
    ctx = SessionContext(principal_id="o1", principal_kind="owner")
    asyncio.run(client.app.state.rpg_rules.add(ctx, yaml.safe_dump(raw)))  # type: ignore[attr-defined]
    return client, store


@pytest.mark.parametrize("base", BASES)
def test_gear_is_bought_sold_added_removed_and_noted_between_games(base: str) -> None:
    client, store = _gear_app()
    number = client.post(base, json={"name": "Ash", "pack": "invented_rules"}).json()["id"]
    buy = {"change": "buy", "item": "weapons:dart_pistol"}
    early = client.post(f"{base}/{number}/gear", json=buy)
    assert early.status_code == 422 and "finished" in early.json()["detail"]
    _finished(store, number)
    row = store.rows[number]
    row.sheet["lifepath"]["credits"] = 1000
    poor = client.post(f"{base}/{number}/gear", json={**buy, "qty": 4})
    assert poor.status_code == 422 and "only Cr1,000" in poor.json()["detail"]
    got = client.post(f"{base}/{number}/gear", json={**buy, "qty": 2})
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["entry"]["cost"] == 600 and view["entry"]["where"] == "shop"
    assert view["lifepath"]["credits"] == 400
    assert view["inventory"]["held"][-1] == {
        "name": "Dart Pistol", "qty": 2, "gear": "weapons:dart_pistol", "note": "Bought for Cr600"
    }  # fmt: skip
    capped = client.post(
        f"{base}/{number}/gear", json={**buy, "item": "weapons:arc_lance", "tl": 8}
    )
    assert capped.status_code == 422 and "up to TL8" in capped.json()["detail"]
    sold = client.post(f"{base}/{number}/gear", json={"change": "sell", "item": "Dart Pistol"})
    assert sold.json()["lifepath"]["credits"] == 550
    added = client.post(
        f"{base}/{number}/gear",
        json={"change": "gain", "item": "Gold Ring", "why": "From Jeff, for a job well done"},
    )
    assert added.json()["entry"]["where"] == "sheet"
    assert (
        client.post(f"{base}/{number}/gear", json={"change": "gain", "item": "x"}).status_code
        == 422
    )
    noted = client.post(
        f"{base}/{number}/gear", json={"change": "note", "item": "gold ring", "why": "Engraved"}
    )
    assert noted.json()["inventory"]["held"][-1]["note"] == "Engraved"
    gone = client.post(
        f"{base}/{number}/gear", json={"change": "lose", "item": "Gold Ring", "why": "Pawned"}
    )
    assert [h["name"] for h in gone.json()["inventory"]["held"]] == ["Dart Pistol"]
    log = store.rows[number].sheet["inventory"]
    assert [e["change"] for e in log] == ["buy", "sell", "gain", "note", "lose"]
    # One save point for the whole visit, from before its first change.
    (before,) = store.snaps
    assert before.kind == "shop" and before.label == "Before outfitting"
    assert before.sheet["lifepath"]["credits"] == 1000
    assert "Dart Pistol" not in before.sheet["lifepath"].get("items", [])
    assert (
        client.post(f"{base}/{number}/gear", json={"change": "steal", "item": "x"}).status_code
        == 422
    )
    store.seated.add(number)
    assert client.post(f"{base}/{number}/gear", json=buy).status_code == 409
