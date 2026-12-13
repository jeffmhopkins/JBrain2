"""The roster routes: the owner lists, makes, reads, edits and deletes characters, uploads and
reads their portraits and the personas', and a debug token reads the roster. Every route is
owner-only, a seated character can be neither edited nor deleted, and a portrait file goes only
when nothing shows it any more."""

from __future__ import annotations

import io
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from jbrain.api import rpg_characters
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted
from jbrain.image_gen.render import ModelNotInstalledError, NoRoomError
from jbrain.llm.errors import LlmTransientError
from jbrain.rpg.intake import IntakeRow, check_build
from jbrain.rpg.portrait import PERSONA_KEY
from jbrain.rpg.store import CharacterRow, StoreError
from jbrain.storage import FsBlobStore

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
_AT = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
REACH = rpg_characters.settings()["kestrel_reach"]
BUILD = {
    "name": "Rook",
    "playbook": "Pilot",
    "actions": {"fly": 2, "scan": 2, "sneak": 2, "charm": 1},
    "ability": "Steady hands",
}


class _Rpg:
    def __init__(self) -> None:
        self.rows: dict[int, CharacterRow] = {}
        self.seated: set[int] = set()
        self.snapshot_keys: dict[int, list[str]] = {}
        self.ctxs: list[SessionContext] = []

    def seed(self, number: int = 1, **over: Any) -> None:
        sheet, story = check_build(REACH, {**BUILD, "drive": "Pay the debt"})
        self.rows[number] = CharacterRow(number, "Rook", {**sheet, **over}, story, None, _AT)

    async def characters(self, ctx: SessionContext) -> list[CharacterRow]:
        self.ctxs.append(ctx)
        return list(self.rows.values())

    async def character(self, ctx: SessionContext, number: int) -> CharacterRow | None:
        self.ctxs.append(ctx)
        return self.rows.get(number)

    async def add_character(
        self, ctx: SessionContext, *, sheet: dict[str, Any], story: dict[str, Any]
    ) -> int:
        number = len(self.rows) + 1
        self.rows[number] = CharacterRow(number, sheet["name"], sheet, story, None, _AT)
        return number

    async def save_character(
        self,
        ctx: SessionContext,
        number: int,
        *,
        sheet: dict[str, Any] | None = None,
        story: dict[str, Any] | None = None,
        portrait_key: str | None = None,
    ) -> bool:
        if sheet is not None and not str(sheet.get("name") or "").strip():
            raise StoreError("A character's sheet needs a name.")
        row = self.rows[number]
        self.rows[number] = CharacterRow(
            number,
            sheet["name"] if sheet else row.name,
            sheet if sheet is not None else row.sheet,
            story if story is not None else row.story,
            portrait_key or row.portrait_key,
            _AT,
        )
        return True

    async def delete_character(self, ctx: SessionContext, number: int) -> bool:
        self.snapshot_keys.pop(number, None)  # its save points go by cascade
        return self.rows.pop(number, None) is not None

    async def snapshots(self, ctx: SessionContext, character: int) -> list[Any]:
        return [SimpleNamespace(portrait_key=k) for k in self.snapshot_keys.get(character, [])]

    async def character_seated(self, ctx: SessionContext, number: int) -> bool:
        return number in self.seated

    async def portrait_in_use(self, ctx: SessionContext, key: str) -> bool:
        return any(r.portrait_key == key for r in self.rows.values()) or any(
            key in keys for keys in self.snapshot_keys.values()
        )


class _Settings:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None:
        self.values[key] = value


def _refuse() -> None:
    raise HTTPException(401)


def _app(
    tmp_path: Path, *, owner: bool = True, debug: bool = True, wired: bool = True
) -> tuple[TestClient, _Rpg, _Settings, FsBlobStore]:
    app = FastAPI()
    app.include_router(rpg_characters.router, prefix="/api")
    app.include_router(rpg_characters.debug_router, prefix="/api")
    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else _refuse
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else _refuse
    rpg, store, blobs = _Rpg(), _Settings(), FsBlobStore(tmp_path).namespace("rpg-portraits")
    app.state.settings_store = store
    if wired:
        app.state.rpg, app.state.rpg_portraits = rpg, blobs
    return TestClient(app), rpg, store, blobs


def _png(colour: tuple[int, int, int] = (10, 200, 10)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (900, 600), colour).save(out, format="PNG")
    return out.getvalue()


def _put(client: TestClient, url: str, data: bytes) -> Any:
    return client.put(url, files={"file": ("me.png", data, "image/png")})


OWNER_ROUTES = [
    ("get", "/api/rpg/characters"),
    ("post", "/api/rpg/characters"),
    ("get", "/api/rpg/characters/1"),
    ("put", "/api/rpg/characters/1"),
    ("delete", "/api/rpg/characters/1"),
    ("get", "/api/rpg/characters/1/portrait"),
    ("put", "/api/rpg/characters/1/portrait"),
    ("post", "/api/rpg/characters/1/portrait/paint"),
    ("post", "/api/rpg/characters/1/portrait/edit"),
    ("get", "/api/rpg/personas/jerv/portrait"),
    ("put", "/api/rpg/personas/jerv/portrait"),
    ("get", "/api/rpg/characters/1/export"),
    ("get", "/api/rpg/characters/1/export.md"),
    ("post", "/api/rpg/characters/import"),
]


@pytest.mark.parametrize(("method", "url"), OWNER_ROUTES)
def test_every_roster_route_is_the_owners(tmp_path: Path, method: str, url: str) -> None:
    client, rpg, _, _ = _app(tmp_path, owner=False)
    rpg.seed()
    assert client.request(method, url).status_code == 401
    assert rpg.ctxs == []


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("get", "/api/debug/rpg/characters"),
        ("get", "/api/debug/rpg/characters/1"),
        ("get", "/api/debug/rpg/characters/1/export"),
        ("get", "/api/debug/rpg/characters/1/export.md"),
        ("post", "/api/debug/rpg/characters/import"),
    ],
)
def test_the_debug_reads_need_a_debug_token(tmp_path: Path, method: str, url: str) -> None:
    client, rpg, _, _ = _app(tmp_path, debug=False)
    rpg.seed()
    assert client.request(method, url).status_code == 401
    assert rpg.ctxs == []


def test_an_unwired_box_says_so(tmp_path: Path) -> None:
    client, _, _, _ = _app(tmp_path, wired=False)
    assert client.get("/api/rpg/characters").status_code == 503
    assert _put(client, "/api/rpg/personas/jerv/portrait", _png()).status_code == 503


@pytest.mark.parametrize(("base", "pid"), [("/api/rpg", "o1"), ("/api/debug/rpg", "debug-console")])
def test_the_roster_is_read_as_the_owner(tmp_path: Path, base: str, pid: str) -> None:
    client, rpg, _, _ = _app(tmp_path)
    rpg.seed()
    listed = client.get(f"{base}/characters").json()
    assert [c["name"] for c in listed] == ["Rook"]
    one = client.get(f"{base}/characters/1").json()
    assert one["setting"] == "kestrel_reach" and one["portrait_url"] is None
    assert one["story"] == {"drive": "Pay the debt"}
    assert client.get(f"{base}/characters/9").status_code == 404
    assert {(c.principal_kind, c.principal_id) for c in rpg.ctxs} == {("owner", pid)}


def test_a_typed_build_is_checked_before_it_is_saved(tmp_path: Path) -> None:
    client, rpg, _, _ = _app(tmp_path)
    body = {**BUILD, "setting": "kestrel_reach", "story": {"flaw": "Reckless"}}
    made = client.post("/api/rpg/characters", json=body)
    assert made.status_code == 201
    assert made.json()["sheet"]["abilities"] == ["Steady hands"]
    assert made.json()["story"] == {"flaw": "Reckless"}
    broken = client.post(
        "/api/rpg/characters", json={**body, "actions": {"fly": 2, "scan": 2, "sneak": 2}}
    )
    assert broken.status_code == 422 and "7 action dots" in broken.json()["detail"]
    nowhere = client.post("/api/rpg/characters", json={**body, "setting": "atlantis"})
    assert nowhere.status_code == 422
    assert len(rpg.rows) == 1


def test_an_edit_is_rechecked_and_refused_while_seated(tmp_path: Path) -> None:
    client, rpg, _, _ = _app(tmp_path)
    rpg.seed()
    got = client.put(
        "/api/rpg/characters/1",
        json={"sheet": {"playbook": "Hacker", "ability": "Backdoor"}, "story": {"voice": "Low"}},
    )
    assert got.status_code == 200
    assert got.json()["sheet"]["playbook"] == "Hacker"
    assert got.json()["story"] == {"drive": "Pay the debt", "voice": "Low"}
    bad = client.put("/api/rpg/characters/1", json={"sheet": {"ability": "Fireball"}})
    assert bad.status_code == 422
    blank = client.put("/api/rpg/characters/1", json={"sheet": {"name": "  "}})
    assert blank.status_code == 422
    assert client.put("/api/rpg/characters/7", json={}).status_code == 404
    rpg.seated.add(1)
    assert client.put("/api/rpg/characters/1", json={"story": {}}).status_code == 409
    assert client.delete("/api/rpg/characters/1").status_code == 409
    assert 1 in rpg.rows


def test_a_traveller_character_is_never_edited_as_a_dice_pool_build(tmp_path: Path) -> None:
    client, rpg, _, _ = _app(tmp_path)
    rpg.seed()
    assert client.get("/api/rpg/characters/1").json()["ruleset"] == "fitd"
    rpg.rows[1] = replace(rpg.rows[1], ruleset="traveller")
    assert client.get("/api/rpg/characters/1").json()["ruleset"] == "traveller"
    refused = client.put("/api/rpg/characters/1", json={"story": {"voice": "Low"}})
    assert refused.status_code == 409 and "own ruleset" in refused.json()["detail"]


def test_a_character_from_an_unknown_setting_keeps_its_build(tmp_path: Path) -> None:
    client, rpg, _, _ = _app(tmp_path)
    rpg.seed(setting="atlantis")
    refused = client.put("/api/rpg/characters/1", json={"sheet": {"ability": "Slipstream"}})
    assert refused.status_code == 422
    renamed = client.put("/api/rpg/characters/1", json={"sheet": {"name": "Ace"}})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Ace"


def test_a_portrait_is_stored_small_served_and_replaced(tmp_path: Path) -> None:
    client, rpg, _, blobs = _app(tmp_path)
    rpg.seed()
    rpg.seed(2)
    assert client.get("/api/rpg/characters/1/portrait").status_code == 404
    up = _put(client, "/api/rpg/characters/1/portrait", _png())
    assert up.status_code == 200
    url = up.json()["portrait_url"]
    first = rpg.rows[1].portrait_key
    assert first and url == f"/api/rpg/characters/1/portrait?v={first[:12]}"
    assert client.get("/api/rpg/characters/1").json()["portrait_url"] == url
    served = client.get(url)
    assert served.status_code == 200 and served.headers["content-type"] == "image/webp"
    assert "immutable" in served.headers["cache-control"]
    with Image.open(io.BytesIO(served.content)) as img:
        assert img.size == (512, 341)
    # The same picture on a second character is one file, kept while either shows it.
    _put(client, "/api/rpg/characters/2/portrait", _png())
    assert rpg.rows[2].portrait_key == first
    _put(client, "/api/rpg/characters/1/portrait", _png((1, 2, 3)))
    assert blobs.path_for(first).exists()
    _put(client, "/api/rpg/characters/2/portrait", _png((1, 2, 3)))
    assert not blobs.path_for(first).exists()
    assert client.delete("/api/rpg/characters/1").status_code == 204
    shared = rpg.rows[2].portrait_key
    assert shared and blobs.path_for(shared).exists()
    assert client.delete("/api/rpg/characters/2").status_code == 204
    assert not blobs.path_for(shared).exists()
    assert client.delete("/api/rpg/characters/2").status_code == 404


def test_a_deleted_character_lets_go_of_the_pictures_its_save_points_held(
    tmp_path: Path,
) -> None:
    client, rpg, _, blobs = _app(tmp_path)
    rpg.seed()
    _put(client, "/api/rpg/characters/1/portrait", _png())
    old = rpg.rows[1].portrait_key
    assert old
    rpg.snapshot_keys[1] = [old]
    _put(client, "/api/rpg/characters/1/portrait", _png((1, 2, 3)))
    new = rpg.rows[1].portrait_key
    assert new and blobs.path_for(old).exists()  # a save point may bring it back
    assert client.delete("/api/rpg/characters/1").status_code == 204
    assert not blobs.path_for(old).exists() and not blobs.path_for(new).exists()


def test_a_bad_upload_is_refused_and_stores_nothing(tmp_path: Path) -> None:
    client, rpg, _, blobs = _app(tmp_path)
    rpg.seed()
    assert _put(client, "/api/rpg/characters/1/portrait", b"<svg/>").status_code == 415
    huge = b"\x89PNG" + b"\x00" * (8 * 1024 * 1024)
    assert _put(client, "/api/rpg/characters/1/portrait", huge).status_code == 413
    assert _put(client, "/api/rpg/characters/5/portrait", _png()).status_code == 404
    assert rpg.rows[1].portrait_key is None and blobs.usage() == (0, 0)


def test_a_key_that_is_not_a_digest_is_never_served(tmp_path: Path) -> None:
    client, rpg, _, _ = _app(tmp_path)
    rpg.seed()
    rpg.rows[1] = CharacterRow(1, "Rook", rpg.rows[1].sheet, {}, "../../etc/passwd", _AT)
    assert client.get("/api/rpg/characters/1").json()["portrait_url"] is None
    assert client.get("/api/rpg/characters/1/portrait").status_code == 404


def test_a_persona_gets_a_portrait_and_an_unknown_one_does_not(tmp_path: Path) -> None:
    client, rpg, store, blobs = _app(tmp_path)
    assert client.get("/api/rpg/personas/jerv/portrait").status_code == 404
    up = _put(client, "/api/rpg/personas/jerv/portrait", _png())
    assert up.status_code == 200
    key = store.values[PERSONA_KEY]["jerv"]
    assert up.json()["portrait_url"] == f"/api/rpg/personas/jerv/portrait?v={key[:12]}"
    assert client.get("/api/rpg/personas/jerv/portrait").status_code == 200
    # A character showing the same picture keeps it when the persona's changes.
    rpg.seed()
    _put(client, "/api/rpg/characters/1/portrait", _png())
    _put(client, "/api/rpg/personas/jerv/portrait", _png((9, 9, 9)))
    assert blobs.path_for(key).exists()
    # agent_for falls back on an unknown name, so only a seatable persona is accepted.
    assert _put(client, "/api/rpg/personas/nobody/portrait", _png()).status_code == 404
    assert client.get("/api/rpg/personas/nobody/portrait").status_code == 404
    # The table's own GM takes a portrait; an agent that never sits at the table does not.
    assert _put(client, "/api/rpg/personas/game_master/portrait", _png()).status_code == 200
    assert _put(client, "/api/rpg/personas/archivist/portrait", _png()).status_code == 404


async def test_the_persona_list_can_carry_portrait_urls(tmp_path: Path) -> None:
    client, _, store, _ = _app(tmp_path)
    store.values[PERSONA_KEY] = {"jerv": "a" * 64, "dave": "not-a-digest"}

    class _Req:
        app = client.app

    urls = await rpg_characters.persona_portrait_urls(_Req(), SessionContext())  # type: ignore[arg-type]
    assert urls == {"jerv": f"/api/rpg/personas/jerv/portrait?v={'a' * 12}"}
    store.values[PERSONA_KEY] = ["broken"]
    assert await rpg_characters.persona_portrait_urls(_Req(), SessionContext()) == {}  # type: ignore[arg-type]


def test_a_character_portrait_a_persona_also_shows_is_kept(tmp_path: Path) -> None:
    client, rpg, _, blobs = _app(tmp_path)
    rpg.seed()
    _put(client, "/api/rpg/personas/jerv/portrait", _png())
    _put(client, "/api/rpg/characters/1/portrait", _png())
    key = rpg.rows[1].portrait_key
    assert key
    _put(client, "/api/rpg/characters/1/portrait", _png((7, 7, 7)))
    assert blobs.path_for(key).exists()
    # A row whose file has gone (a restore without blobs) reads as no portrait, not a 500.
    blobs.path_for(key).unlink()
    assert client.get("/api/rpg/personas/jerv/portrait").status_code == 404


def test_only_the_current_version_url_is_cached_for_good(tmp_path: Path) -> None:
    client, rpg, _, _ = _app(tmp_path)
    rpg.seed()
    url = _put(client, "/api/rpg/characters/1/portrait", _png()).json()["portrait_url"]
    assert "immutable" in client.get(url).headers["cache-control"]
    stale = client.get("/api/rpg/characters/1/portrait?v=000000000000")
    assert stale.status_code == 200 and stale.headers["cache-control"] == "private, no-cache"


def test_a_typed_build_takes_whole_numbers_only(tmp_path: Path) -> None:
    client, rpg, _, _ = _app(tmp_path)
    body = {**BUILD, "setting": "kestrel_reach", "actions": {**BUILD["actions"], "charm": True}}
    assert client.post("/api/rpg/characters", json=body).status_code == 422
    assert rpg.rows == {}


# ---------- the intake ----------


class _Intakes:
    def __init__(self) -> None:
        self.rows: dict[int, IntakeRow] = {}

    async def add(self, ctx: SessionContext, *, setting: str, messages: Any, proposal: Any) -> int:
        number = len(self.rows) + 1
        self.rows[number] = IntakeRow(number, setting, messages, proposal)
        return number

    async def get(self, ctx: SessionContext, number: int) -> IntakeRow | None:
        return self.rows.get(number)

    async def save(self, ctx: SessionContext, number: int, *, messages: Any, proposal: Any) -> bool:
        row = self.rows[number]
        self.rows[number] = IntakeRow(number, row.setting, messages, proposal)
        return True

    async def claim(self, ctx: SessionContext, number: int) -> IntakeRow | None:
        return self.rows.pop(number, None)


class _Llm:
    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls = 0

    async def converse(self, task: str, **_: Any) -> Any:
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(text=reply)


PROPOSED = (
    "Rook flies anything.\n```json\n"
    + json.dumps({**BUILD, "drive": "Pay the debt", "voice": "Laconic"})
    + "\n```"
)


def _intake_app(
    tmp_path: Path, *replies: str | Exception, owner: bool = True, debug: bool = True
) -> tuple[TestClient, _Rpg, _Intakes]:
    client, rpg, _, _ = _app(tmp_path, owner=owner, debug=debug)
    intakes = _Intakes()
    client.app.state.rpg_intakes = intakes  # type: ignore[attr-defined]
    client.app.state.llm_router = _Llm(*replies)  # type: ignore[attr-defined]
    return client, rpg, intakes


@pytest.mark.parametrize("base", ["/api/rpg", "/api/debug/rpg"])
def test_an_intake_talks_proposes_and_saves_a_character(tmp_path: Path, base: str) -> None:
    client, rpg, intakes = _intake_app(tmp_path, "What is she running from?", PROPOSED)
    started = client.post(
        f"{base}/intake", json={"setting": "kestrel_reach", "text": "A pilot who owes money"}
    )
    assert started.status_code == 200
    assert started.json() == {
        "intake_id": 1,
        "reply": "What is she running from?",
        "proposal": None,
    }
    early = client.post(f"{base}/intake/1", json={"accept": True})
    assert early.status_code == 409 and "hasn't proposed" in early.json()["detail"]
    went = client.post(f"{base}/intake/1", json={"text": "A loan shark"}).json()
    assert went["reply"] == "Rook flies anything." and went["proposal"]["playbook"] == "Pilot"
    assert len(intakes.rows[1].messages) == 4
    unknown = client.post(f"{base}/intake/1", json={"accept": True, "edits": {"stress": 0}})
    assert unknown.status_code == 422
    broken = client.post(f"{base}/intake/1", json={"accept": True, "edits": {"ability": "X"}})
    assert broken.status_code == 422 and rpg.rows == {}
    saved = client.post(
        f"{base}/intake/1",
        json={"accept": True, "edits": {"name": "Rook Vance", "flaw": "Never says no"}},
    )
    assert saved.status_code == 201
    body = saved.json()
    assert body["name"] == "Rook Vance" and body["story"]["voice"] == "Laconic"
    assert body["sheet"]["setting"] == "kestrel_reach" and intakes.rows == {}
    assert body["story"]["flaw"] == "Never says no"
    assert client.post(f"{base}/intake/1", json={"text": "hi"}).status_code == 404


def test_an_intake_refuses_what_it_cannot_take(tmp_path: Path) -> None:
    client, _, intakes = _intake_app(tmp_path, "Hello")
    nowhere = client.post("/api/rpg/intake", json={"setting": "atlantis", "text": "hi"})
    assert nowhere.status_code == 422
    blank = client.post("/api/rpg/intake", json={"setting": "kestrel_reach", "text": " "})
    assert blank.status_code == 422 and intakes.rows == {}
    client.post("/api/rpg/intake", json={"setting": "kestrel_reach", "text": "hi"})
    assert client.post("/api/rpg/intake/1", json={}).status_code == 422
    assert client.post("/api/rpg/intake/1", json={"text": "  "}).status_code == 422
    intakes.rows[1] = IntakeRow(1, "atlantis", [], None)
    assert client.post("/api/rpg/intake/1", json={"text": "hi"}).status_code == 422


@pytest.mark.parametrize(
    ("url", "owner", "debug"),
    [
        ("/api/rpg/intake", False, True),
        ("/api/rpg/intake/1", False, True),
        ("/api/debug/rpg/intake", True, False),
        ("/api/debug/rpg/intake/1", True, False),
    ],
)
def test_the_intake_is_the_owners_or_a_debug_tokens(
    tmp_path: Path, url: str, owner: bool, debug: bool
) -> None:
    client, rpg, intakes = _intake_app(tmp_path, "Hi", owner=owner, debug=debug)
    intakes.rows[1] = IntakeRow(1, "kestrel_reach", [], {**BUILD})
    body = {"setting": "kestrel_reach", "text": "x", "accept": True}
    assert client.post(url, json=body).status_code == 401
    assert client.app.state.llm_router.calls == 0  # type: ignore[attr-defined]
    assert list(intakes.rows) == [1] and rpg.rows == {}


def test_a_model_that_cannot_answer_is_a_503(tmp_path: Path) -> None:
    client, _, intakes = _intake_app(
        tmp_path, LlmTransientError("down"), "Hi", LlmTransientError("down")
    )
    body = {"setting": "kestrel_reach", "text": "x"}
    assert client.post("/api/rpg/intake", json=body).status_code == 503
    assert intakes.rows == {}
    client.post("/api/rpg/intake", json=body)
    got = client.post("/api/rpg/intake/1", json={"text": "more"})
    assert got.status_code == 503 and len(intakes.rows[1].messages) == 2


def test_a_second_accept_saves_nothing(tmp_path: Path) -> None:
    client, rpg, intakes = _intake_app(tmp_path)
    intakes.rows[1] = IntakeRow(1, "kestrel_reach", [], {**BUILD})

    async def lost(ctx: SessionContext, number: int) -> IntakeRow | None:
        return None  # another accept claimed it first

    intakes.claim = lost  # type: ignore[method-assign]
    assert client.post("/api/rpg/intake/1", json={"accept": True}).status_code == 404
    assert rpg.rows == {}


def test_an_unwired_intake_says_so(tmp_path: Path) -> None:
    client, _, _, _ = _app(tmp_path)
    got = client.post("/api/rpg/intake", json={"setting": "kestrel_reach", "text": "x"})
    assert got.status_code == 503


# ---------- painting a portrait on the box ----------


class _Render:
    """The shared render core's no-store path: records the ask, answers with a PNG or fails."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.asks: list[dict[str, Any]] = []

    async def render_generate(self, **kw: Any) -> tuple[bytes, Any, Any]:
        self.asks.append(kw)
        if self.error:
            raise self.error
        out = io.BytesIO()
        Image.new("RGB", (512, 512), (90, 60, 30)).save(out, format="PNG")
        return out.getvalue(), None, None

    async def render_edit(self, **kw: Any) -> tuple[bytes, Any]:
        self.asks.append(kw)
        if self.error:
            raise self.error
        out = io.BytesIO()
        Image.new("RGB", (512, 512), (30, 60, 90)).save(out, format="PNG")
        return out.getvalue(), None


def _painting(tmp_path: Path, render: _Render | None) -> tuple[TestClient, _Rpg, FsBlobStore]:
    client, rpg, _, blobs = _app(tmp_path)
    cast_app: Any = client.app
    cast_app.state.image_render = render
    rpg.seed()
    row = rpg.rows[1]
    rpg.rows[1] = replace(row, story={**row.story, "look": "lean, grey-eyed, a flight jacket"})
    return client, rpg, blobs


def _is_webp(out: Any) -> bool:
    return out.headers["content-type"] == "image/webp" and out.content[8:12] == b"WEBP"


def test_a_portrait_is_painted_from_the_characters_own_look(tmp_path: Path) -> None:
    render = _Render()
    client, rpg, _ = _painting(tmp_path, render)
    look = rpg.rows[1].story["look"]
    out = client.post("/api/rpg/characters/1/portrait/paint", json={})
    assert out.status_code == 200 and _is_webp(out)
    assert out.headers["cache-control"] == "no-store"
    # The cheap render: square at the 512 preset, never anything bigger.
    ask = render.asks[0]
    assert (ask["aspect"], ask["resolution"]) == ("square", "tiny")
    assert "Rook" in ask["prompt"] and look in ask["prompt"] and "No text" in ask["prompt"]


def test_a_paint_is_a_preview_that_moves_nothing(tmp_path: Path) -> None:
    """Backing out of a paint must leave the old face: nothing is stored until the owner keeps
    the preview with the ordinary upload."""
    client, rpg, blobs = _painting(tmp_path, _Render())
    _put(client, "/api/rpg/characters/1/portrait", _png())
    old = rpg.rows[1].portrait_key
    assert old
    out = client.post("/api/rpg/characters/1/portrait/paint", json={})
    assert out.status_code == 200
    assert rpg.rows[1].portrait_key == old and blobs.path_for(old).exists()
    assert len([p for p in tmp_path.rglob("*") if p.is_file()]) == 1
    kept = client.put(
        "/api/rpg/characters/1/portrait",
        files={"file": ("painted.webp", out.content, "image/webp")},
    )
    assert kept.status_code == 200 and rpg.rows[1].portrait_key != old


def test_the_owners_words_replace_the_look(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    client.post("/api/rpg/characters/1/portrait/paint", json={"prompt": "a scarred pilot"})
    assert "a scarred pilot" in render.asks[0]["prompt"]


def test_nothing_to_paint_from_is_refused_before_rendering(tmp_path: Path) -> None:
    render = _Render()
    client, rpg, _ = _painting(tmp_path, render)
    rpg.rows[1] = replace(rpg.rows[1], story={**rpg.rows[1].story, "look": ""})
    out = client.post("/api/rpg/characters/1/portrait/paint", json={})
    assert out.status_code == 422 and "Appearance" in out.json()["detail"]
    assert render.asks == []


def test_painting_needs_an_owner_and_a_character(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    assert client.post("/api/rpg/characters/9/portrait/paint", json={}).status_code == 404
    refused, rpg, _, _ = _app(tmp_path, owner=False)
    rpg.seed()
    assert refused.post("/api/rpg/characters/1/portrait/paint", json={}).status_code == 401
    assert render.asks == []


def test_a_box_without_image_generation_says_so(tmp_path: Path) -> None:
    client, _, _ = _painting(tmp_path, None)
    out = client.post("/api/rpg/characters/1/portrait/paint", json={})
    assert out.status_code == 503 and "not set up" in out.json()["detail"]


_RENDER_FAILURES = [
    (NoRoomError("Not enough memory beside the language model."), 503),
    (ModelNotInstalledError("FLUX.2 [klein] is not installed."), 400),
    (ImageGenInterrupted("stopped"), 409),
    (ImageGenError("boom"), 502),
]


@pytest.mark.parametrize(("error", "status"), _RENDER_FAILURES)
def test_a_failed_render_says_why(tmp_path: Path, error: Exception, status: int) -> None:
    client, _, _ = _painting(tmp_path, _Render(error))
    assert client.post("/api/rpg/characters/1/portrait/paint", json={}).status_code == status


def test_a_render_that_is_not_a_picture_is_a_502(tmp_path: Path) -> None:
    render = _Render()

    async def _junk(**kw: Any) -> tuple[bytes, Any, Any]:
        return b"not a picture", None, None

    render.render_generate = _junk  # type: ignore[method-assign]
    client, _, _ = _painting(tmp_path, render)
    assert client.post("/api/rpg/characters/1/portrait/paint", json={}).status_code == 502


def test_an_overlong_prompt_is_refused(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    out = client.post("/api/rpg/characters/1/portrait/paint", json={"prompt": "x" * 601})
    assert out.status_code == 422 and render.asks == []


# ---------- editing a portrait by the owner's words ----------


def _edit(client: TestClient, prompt: str, source: bytes | None = None) -> Any:
    files = {"file": ("preview.webp", source, "image/webp")} if source is not None else None
    return client.post("/api/rpg/characters/1/portrait/edit", data={"prompt": prompt}, files=files)


def test_an_edit_changes_the_stored_portrait_into_a_preview(tmp_path: Path) -> None:
    render = _Render()
    client, rpg, blobs = _painting(tmp_path, render)
    _put(client, "/api/rpg/characters/1/portrait", _png())
    old = rpg.rows[1].portrait_key
    assert old
    out = _edit(client, " give her a scar ")
    assert out.status_code == 200 and _is_webp(out)
    ask = render.asks[0]
    # The source is the stored portrait itself, edited at the same cheap 512 budget as a paint.
    assert ask["prompt"] == "give her a scar" and ask["resolution"] == "tiny"
    assert ask["source_bytes"] == blobs.path_for(old).read_bytes()
    assert rpg.rows[1].portrait_key == old


def test_an_edit_of_an_unkept_preview_stacks_on_it(tmp_path: Path) -> None:
    render = _Render()
    client, rpg, _ = _painting(tmp_path, render)
    painted = client.post("/api/rpg/characters/1/portrait/paint", json={}).content
    out = _edit(client, "add a parrot", painted)
    assert out.status_code == 200 and _is_webp(out)
    source = render.asks[1]["source_bytes"]
    assert source[8:12] == b"WEBP" and rpg.rows[1].portrait_key is None


def test_an_edit_source_that_is_not_a_picture_is_refused(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    assert _edit(client, "add a hat", b"not a picture").status_code == 415
    assert render.asks == []


def test_an_oversize_edit_source_is_refused(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    big = b"\x89PNG\r\n\x1a\n" + b"0" * (8 * 1024 * 1024)
    assert _edit(client, "add a hat", big).status_code == 413
    assert render.asks == []


def test_an_empty_file_part_edits_the_stored_portrait(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    _put(client, "/api/rpg/characters/1/portrait", _png())
    out = client.post(
        "/api/rpg/characters/1/portrait/edit",
        data={"prompt": "add a hat"},
        files={"file": ("", b"", "application/octet-stream")},
    )
    assert out.status_code == 200 and len(render.asks) == 1


def test_nothing_to_edit_is_refused_before_rendering(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    out = _edit(client, "add a hat")
    assert out.status_code == 409 and "paint or upload" in out.json()["detail"]
    assert render.asks == []


@pytest.mark.parametrize("prompt", ["", "   ", "x" * 601])
def test_an_edit_needs_words(tmp_path: Path, prompt: str) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    _put(client, "/api/rpg/characters/1/portrait", _png())
    assert _edit(client, prompt).status_code == 422 and render.asks == []


def test_editing_needs_an_owner_a_character_and_the_image_model(tmp_path: Path) -> None:
    render = _Render()
    client, _, _ = _painting(tmp_path, render)
    body = {"prompt": "add a hat"}
    assert client.post("/api/rpg/characters/9/portrait/edit", data=body).status_code == 404
    refused, rpg, _, _ = _app(tmp_path, owner=False)
    rpg.seed()
    assert refused.post("/api/rpg/characters/1/portrait/edit", data=body).status_code == 401
    bare, _, _ = _painting(tmp_path, None)
    assert bare.post("/api/rpg/characters/1/portrait/edit", data=body).status_code == 503
    assert render.asks == []


@pytest.mark.parametrize(("error", "status"), _RENDER_FAILURES)
def test_a_failed_edit_says_why(tmp_path: Path, error: Exception, status: int) -> None:
    client, _, _ = _painting(tmp_path, _Render(error))
    _put(client, "/api/rpg/characters/1/portrait", _png())
    assert _edit(client, "add a hat").status_code == status
