"""The RPG campaign routes: the owner and a debug token reach the same campaign service, every
refusal maps to its status, and nothing the GM keeps hidden is served."""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_campaigns
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.rpg import campaign as cm
from tests.unit.test_rpg_campaign import CTX, PRIVATE, Blobs, FakeRpg, Kv, Maker, sheet

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
BASES = ["/api/rpg", "/api/debug/rpg"]


def _refuse() -> None:
    raise HTTPException(401)


def _app(
    *, owner: bool = True, debug: bool = True, wired: bool = True, runner: bool = True
) -> tuple[TestClient, FakeRpg]:
    app = FastAPI()
    app.include_router(rpg_campaigns.router, prefix="/api")
    app.include_router(rpg_campaigns.debug_router, prefix="/api")
    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else _refuse
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else _refuse
    rpg = FakeRpg()
    if wired:
        app.state.rpg_campaigns = cm.Campaigns(
            rpg,  # type: ignore[arg-type]
            cm.SettingLibrary(Blobs(), Kv()),
            random.Random(3),
        )
    if runner:
        app.state.rpg_runner = Maker(rpg)
    return TestClient(app), rpg


async def _seed(rpg: FakeRpg) -> int:
    return await rpg.add_character(CTX, sheet=sheet("Rook"), story={})


@pytest.mark.parametrize("base", BASES)
async def test_a_campaign_is_made_enrolled_played_and_recapped(base: str) -> None:
    client, rpg = _app()
    rook = await _seed(rpg)
    settings = client.get(f"{base}/settings").json()
    reach = next(s for s in settings if s["id"] == "kestrel_reach")
    assert reach["plots"] and "gm_notes" not in reach
    assert "Graveyard's warships were not crewed" not in client.get(f"{base}/settings").text
    made = client.post(f"{base}/campaigns", json={"setting": "kestrel_reach", "title": "Debts"})
    assert made.status_code == 201
    camp = made.json()["id"]
    assert (
        client.post(f"{base}/campaigns/{camp}/enrol", json={"character_id": rook}).status_code
        == 204
    )
    assert [c["title"] for c in client.get(f"{base}/campaigns").json()] == ["Debts"]
    seats = [{"seat": "s1", "kind": "owner", "character_id": rook}]
    game = client.post(f"{base}/campaigns/{camp}/games", json={"kind": "starter", "seats": seats})
    assert game.status_code == 201
    gid = game.json()["game_id"]
    busy = client.post(f"{base}/campaigns/{camp}/games", json={"kind": "starter", "seats": seats})
    assert busy.status_code == 409
    wrong = client.post(f"{base}/campaigns/{camp}/stage", json={"stage": "end"})
    assert wrong.status_code == 422
    rpg.games_[gid] = replace(
        rpg.games_[gid], status="done", transcript=[{"t": "end", "summary": "Done."}]
    )
    svc = client.app.state.rpg_campaigns  # type: ignore[attr-defined]
    await svc.after_game(CTX, camp, gid)
    down = client.post(
        f"{base}/campaigns/{camp}/downtime",
        json={"character_id": rook, "action": "train", "track": "prowess"},
    )
    assert down.status_code == 200 and down.json()["left"] == 1
    adv = client.post(f"{base}/characters/{rook}/advance", json={"action": "fly"})
    assert adv.status_code == 422 and "not full" in adv.json()["detail"]
    assert client.post(f"{base}/campaigns/{camp}/stage", json={"stage": "mid"}).status_code == 204
    detail = client.get(f"{base}/campaigns/{camp}").json()
    assert detail["stage"] == "mid" and detail["kinds"] == ["mid", "one_off"]
    recap = client.get(f"{base}/campaigns/{camp}/recap").json()
    assert recap["story"][0]["text"] == "Done." and recap["crew"][0]["name"] == "Rook"
    note = await svc.add_thread(CTX, camp, name="Old channels", pitch="Listening.")
    assert "Old channels" not in client.get(f"{base}/campaigns/{camp}/recap").text
    chose = client.post(f"{base}/campaigns/{camp}/threads/{note}/choose")
    assert chose.status_code == 204
    assert "Old channels" in client.get(f"{base}/campaigns/{camp}/recap").text


@pytest.mark.parametrize("base", BASES)
def test_refusals_map_to_their_status(base: str) -> None:
    client, _ = _app()
    assert client.get(f"{base}/campaigns/9").status_code == 404
    assert client.get(f"{base}/campaigns/9/recap").status_code == 404
    assert client.post(f"{base}/campaigns/9/enrol", json={"character_id": 1}).status_code == 404
    assert client.post(f"{base}/campaigns/9/threads/1/choose").status_code == 404
    bad = client.post(f"{base}/campaigns", json={"setting": "nowhere", "title": "x"})
    assert bad.status_code == 404
    assert client.post(f"{base}/campaigns", json={"setting": "kestrel_reach"}).status_code == 422
    assert client.get(f"{base}/campaigns/0").status_code == 422
    assert (
        client.post(
            f"{base}/campaigns/1/downtime", json={"character_id": 1, "action": "nap"}
        ).status_code
        == 422
    )
    assert client.post(f"{base}/characters/9/advance", json={"action": "fly"}).status_code == 404


@pytest.mark.parametrize("base", BASES)
def test_a_private_pack_is_added_listed_and_removed(base: str) -> None:
    client, _ = _app()
    added = client.post(f"{base}/settings", json={"text": PRIVATE})
    assert added.status_code == 201 and added.json()["private"] is True
    assert "A secret" not in added.text
    assert "my_reach" in {s["id"] for s in client.get(f"{base}/settings").json()}
    assert client.post(f"{base}/settings", json={"text": "{: nope"}).status_code == 422
    made = client.post(f"{base}/campaigns", json={"setting": "my_reach", "title": "Mine"})
    assert made.status_code == 201
    assert client.delete(f"{base}/settings/my_reach").status_code == 409
    assert client.delete(f"{base}/settings/nope").status_code == 404
    assert client.delete(f"{base}/settings/Bad-Id").status_code == 422


def test_a_loaded_pack_s_art_starts_painting_and_a_fault_there_loses_no_pack() -> None:
    client, _ = _app()
    loaded: list[str] = []

    class Painter:
        async def load_art(self, ctx: SessionContext, setting: Any) -> None:
            loaded.append(setting.id)
            raise OSError("the art store is down")

    client.app.state.rpg_pictures = Painter()  # type: ignore[attr-defined]
    assert client.post("/api/rpg/settings", json={"text": PRIVATE}).status_code == 201
    assert loaded == ["my_reach"]


def test_a_pack_no_campaign_plays_in_can_be_removed() -> None:
    client, _ = _app()
    client.post("/api/rpg/settings", json={"text": PRIVATE})
    assert client.delete("/api/rpg/settings/my_reach").status_code == 204


@pytest.mark.parametrize("base", BASES)
def test_unwired_services_answer_503(base: str) -> None:
    client, _ = _app(wired=False, runner=False)
    assert client.get(f"{base}/campaigns").status_code == 503
    client, rpg = _app(runner=False)
    camp = client.post(f"{base}/campaigns", json={"setting": "kestrel_reach", "title": "x"}).json()
    seats: list[dict[str, Any]] = [{"seat": "s1", "kind": "owner", "character_id": 1}]
    got = client.post(
        f"{base}/campaigns/{camp['id']}/games", json={"kind": "starter", "seats": seats}
    )
    assert got.status_code == 503


def test_each_router_needs_its_own_principal() -> None:
    client, _ = _app(owner=False, debug=False)
    assert client.get("/api/rpg/campaigns").status_code == 401
    assert client.get("/api/debug/rpg/campaigns").status_code == 401
    assert client.post("/api/rpg/settings", json={"text": PRIVATE}).status_code == 401
    assert client.post("/api/debug/rpg/settings", json={"text": PRIVATE}).status_code == 401
    for base in BASES:
        assert client.patch(f"{base}/campaigns/1", json={"archived": True}).status_code == 401
        assert client.delete(f"{base}/campaigns/1").status_code == 401


@pytest.mark.parametrize("base", BASES)
def test_a_campaign_is_edited_and_deleted(base: str) -> None:
    client, _ = _app()
    camp = client.post(f"{base}/campaigns", json={"setting": "kestrel_reach", "title": "A"}).json()
    got = client.patch(f"{base}/campaigns/{camp['id']}", json={"title": "B", "archived": True})
    assert got.status_code == 200 and got.json()["title"] == "B" and got.json()["archived"]
    assert client.patch(f"{base}/campaigns/{camp['id']}", json={"title": ""}).status_code == 422
    assert client.delete(f"{base}/campaigns/{camp['id']}").status_code == 204
    assert client.delete(f"{base}/campaigns/{camp['id']}").status_code == 404
    assert client.patch(f"{base}/campaigns/{camp['id']}", json={}).status_code == 404


@pytest.mark.parametrize("base", BASES)
async def test_a_character_s_campaign_log_is_read_added_to_edited_and_trimmed(base: str) -> None:
    client, rpg = _app()
    rook = await _seed(rpg)
    camp = client.post(
        f"{base}/campaigns", json={"setting": "kestrel_reach", "title": "Debts"}
    ).json()["id"]
    url = f"{base}/campaigns/{camp}/characters/{rook}/log"
    assert client.get(url).status_code == 404  # not enrolled yet
    client.post(f"{base}/campaigns/{camp}/enrol", json={"character_id": rook})
    assert client.get(url).json() == []
    assert client.post(url, json={"text": "   "}).status_code == 422
    assert client.post(url, json={"text": "x" * 501}).status_code == 422
    got = client.post(url, json={"text": "  Owes Marr 200 Cr. "}).json()
    assert [(e["text"], e["by"]) for e in got] == [("Owes Marr 200 Cr.", "owner")]
    assert got[0]["at"]
    # A seat's line lands while the owner has the log open.
    rpg.logs[(camp, rook)].insert(0, {"at": "t", "by": "seat", "text": "Met Ivo."})
    stale = client.patch(f"{url}/0", json={"was": "Owes Marr 200 Cr.", "text": "Paid Marr."})
    assert stale.status_code == 409
    edited = client.patch(f"{url}/1", json={"was": "Owes Marr 200 Cr.", "text": "Paid Marr."})
    assert [e["text"] for e in edited.json()] == ["Met Ivo.", "Paid Marr."]
    assert edited.json()[1]["by"] == "owner"
    gone = client.patch(f"{url}/0", json={"was": "Met Ivo.", "text": None}).json()
    assert [e["text"] for e in gone] == ["Paid Marr."]
    assert client.patch(f"{url}/5", json={"was": "x"}).status_code == 409
    assert client.patch(f"{url}/9999", json={"was": "x"}).status_code == 422
    assert client.get(f"{base}/campaigns/{camp}/characters/{rook + 99}/log").status_code == 404


async def test_an_edit_that_loses_the_race_to_save_is_a_conflict() -> None:
    rpg = FakeRpg()
    svc = cm.Campaigns(rpg, cm.SettingLibrary(Blobs(), Kv()), random.Random(3))  # type: ignore[arg-type]
    rook = await _seed(rpg)
    camp = await svc.create(CTX, setting_id="kestrel_reach", title="Debts")
    await svc.enrol(CTX, camp, rook)
    await svc.add_character_log(CTX, camp, rook, "Owes Marr.")

    async def lost(*_: Any, **__: Any) -> bool:
        return False

    rpg.save_log = lost  # type: ignore[method-assign]
    with pytest.raises(cm.ConflictError):
        await svc.edit_character_log(CTX, camp, rook, 0, was="Owes Marr.", text="Paid.")
    with pytest.raises(cm.NotFoundError):
        await svc.add_character_log(CTX, camp + 50, rook, "x")
