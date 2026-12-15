"""The scene-picture routes (`api/rpg_pictures.py`): owner-only, mirrored for a debug token,
each refusal its own status, and a picture served only once it is painted. A security path,
so every route is tested for its scope check."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from jbrain.api import rpg_pictures
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.rpg.campaign import NotFoundError
from jbrain.rpg.pictures import PictureBusyError, PicturesUnavailableError, place_token
from jbrain.rpg.setting import Art, load_settings
from jbrain.rpg.store import ArtRow, GameRow, PictureRow

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
DEBUG = PrincipalInfo(id="cap1", kind="capability_token", label="token")
AT = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
KEY = "ab" * 32


def game(transcript: list[dict[str, Any]] | None = None, *, on: bool = True) -> GameRow:
    return GameRow(
        3,
        7,
        "starter",
        "The Lantern job",
        "waiting",
        1,
        {"seats": [], "pending": None, "scene": {"title": "Dock nine", "look": "Dock nine, cold."}},
        AT,
        transcript
        if transcript is not None
        else [
            {"t": "narration", "seat": "gm", "text": "The airlock hisses."},
            {"t": "speech", "seat": "s1", "text": "Go."},
        ],
        pictures=on,
    )


def pic(number: int, status: str = "ready", key: str | None = KEY) -> PictureRow:
    return PictureRow(number, 3, 0, "scene", status, "Dock nine.", key, None, AT)


class Store:
    def __init__(self) -> None:
        self.seen: list[tuple[str, SessionContext]] = []
        self.row: GameRow | None = game()
        self.rows = [pic(1), pic(2, "painting", None)]
        self.switched: list[bool] = []

    async def game(self, ctx: SessionContext, number: int) -> GameRow | None:
        self.seen.append(("game", ctx))
        return self.row if number == 3 else None

    async def pictures(self, ctx: SessionContext, number: int) -> list[PictureRow]:
        self.seen.append(("pictures", ctx))
        return self.rows

    async def picture(self, ctx: SessionContext, number: int, pid: int) -> PictureRow | None:
        self.seen.append(("picture", ctx))
        return next((p for p in self.rows if p.id == pid and number == 3), None)

    async def character(self, ctx: SessionContext, number: int) -> Any:
        return None

    async def notes(self, ctx: SessionContext, campaign: int, kind: str | None = None) -> Any:
        return [SimpleNamespace(visibility="table", body={"name": "Sela", "look": "Gray braid."})]

    async def campaign(self, ctx: SessionContext, number: int) -> Any:
        return SimpleNamespace(setting="death_station") if number == 7 else None

    async def set_game_pictures(self, ctx: SessionContext, number: int, *, on: bool) -> bool:
        self.seen.append(("switch", ctx))
        self.switched.append(on)
        return number == 3


class Painter:
    def __init__(self, blobs: Path) -> None:
        self.error: Exception | None = None
        self.asked: list[dict[str, Any]] = []
        self.dir = blobs
        self.can = True
        self.loaded: list[tuple[str, bool]] = []

    @property
    def blobs(self) -> Any:
        painter = self

        class Blobs:
            def path_for(self, sha256: str) -> Path:
                return painter.dir / sha256

        return Blobs()

    def available(self) -> bool:
        return self.can

    live: bool = True

    def painting(self, game: int) -> bool:
        return self.live

    async def art_progress(self, ctx: SessionContext, pack: str) -> list[ArtRow]:
        return [ArtRow(pack, "place", "hub", "The hub's words.", "ready", "a" * 64, None)]

    async def load_art(self, ctx: SessionContext, setting: Any, *, force: bool = False) -> None:
        self.loaded.append((setting.id, force))

    async def paint(self, ctx: SessionContext, game: int, **kw: Any) -> int:
        if self.error is not None:
            raise self.error
        self.asked.append(kw)
        return 2


def app_with(
    store: Store | None, painter: Painter | None, *, owner: bool = True, debug: bool = True
) -> FastAPI:
    app = FastAPI()
    app.include_router(rpg_pictures.router, prefix="/api")
    app.include_router(rpg_pictures.debug_router, prefix="/api")
    if store is not None:
        app.state.rpg = store
    if painter is not None:
        app.state.rpg_pictures = painter

    def deny() -> PrincipalInfo:
        raise HTTPException(403, "no")

    app.dependency_overrides[owner_only] = (lambda: OWNER) if owner else deny
    app.dependency_overrides[current_debug_principal] = (lambda: DEBUG) if debug else deny
    return app


ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/games/3/pictures", None),
    ("PUT", "/games/3/pictures/on", {"on": False}),
    ("POST", "/games/3/pictures", {"what": ""}),
    ("GET", "/games/3/pictures/1/image", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_refuses_without_the_owner_or_a_debug_token(
    method: str, path: str, body: dict[str, Any] | None, tmp_path: Path
) -> None:
    client = TestClient(app_with(Store(), Painter(tmp_path), owner=False, debug=False))
    assert client.request(method, f"/api/rpg{path}", json=body).status_code == 403
    assert client.request(method, f"/api/debug/rpg{path}", json=body).status_code == 403


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_an_unwired_box_is_a_503(method: str, path: str, body: dict[str, Any] | None) -> None:
    client = TestClient(app_with(None, None))
    assert client.request(method, f"/api/rpg{path}", json=body).status_code == 503


def test_the_list_carries_the_switch_and_urls_only_for_painted_pictures(tmp_path: Path) -> None:
    store = Store()
    client = TestClient(app_with(store, Painter(tmp_path)))
    got = client.get("/api/rpg/games/3/pictures").json()
    assert got["available"] and got["on"] and got["painting"]
    ready, painting = got["pictures"]
    assert ready["url"] == f"/api/rpg/games/3/pictures/1/image?v={KEY[:12]}"
    assert painting["url"] is None and painting["status"] == "painting"
    assert {ctx.principal_kind for _, ctx in store.seen} == {"owner"}
    debug = TestClient(app_with(store, Painter(tmp_path)))
    assert debug.get("/api/debug/rpg/games/3/pictures").status_code == 200
    assert client.get("/api/rpg/games/4/pictures").status_code == 404
    # A row painting with no render behind it reads as lost, so the screen stops waiting.
    idle = Painter(tmp_path)
    idle.live = False
    lost = TestClient(app_with(store, idle)).get("/api/rpg/games/3/pictures").json()
    assert not lost["painting"] and lost["pictures"][1]["status"] == "failed"
    assert lost["pictures"][1]["reason"] == "The picture was lost."


def test_the_switch_is_set_and_a_missing_game_is_a_404(tmp_path: Path) -> None:
    store = Store()
    client = TestClient(app_with(store, Painter(tmp_path)))
    assert client.put("/api/rpg/games/3/pictures/on", json={"on": False}).json() == {"on": False}
    assert store.switched == [False]
    assert client.put("/api/rpg/games/4/pictures/on", json={"on": True}).status_code == 404
    # Strictly a bool: "no" is not off.
    assert client.put("/api/rpg/games/3/pictures/on", json={"on": "no"}).status_code == 422


def test_picture_this_paints_the_gm_s_newest_words_or_the_owner_s(tmp_path: Path) -> None:
    store, painter = Store(), Painter(tmp_path)
    client = TestClient(app_with(store, painter))
    got = client.post("/api/rpg/games/3/pictures", json={"what": ""})
    assert got.status_code == 202 and got.json()["id"] == 2
    # Painted in the scene's place, never from its title, with the looks of who may be seen.
    assert painter.asked[0] == {
        "at": 1,
        "source": "asked",
        "words": "The airlock hisses.",
        "place": "Dock nine, cold.",
        "people": {"Sela": "Gray braid."},
        "faces": {},
        "scene_from": None,
        "hidden": set(),
        "look": "",
        "pack": "",
        "art_place": "",
    }
    client.post("/api/rpg/games/3/pictures", json={"what": "  The broker's office. "})
    assert painter.asked[1]["words"] == "The broker's office."
    # Words the owner typed may be another place: never painted as this scene's.
    assert painter.asked[1]["scene_from"] is None
    # Words the GM took back are not what the table sees now.
    store.row = game(
        [
            {"t": "narration", "seat": "gm", "text": "Old."},
            {"t": "narration", "seat": "gm", "text": "Wrong."},
            {"t": "retract", "seat": "gm", "of": [1], "why": "x"},
        ]
    )
    client.post("/api/rpg/games/3/pictures", json={})
    assert painter.asked[2]["words"] == "Old."
    # Nor is a picture under them a place to paint against.
    assert painter.asked[2]["hidden"] == {1}
    # The runner's own notice and a line of pure talk show nothing: the line before is painted
    # (the budget notice came out as flowers on the box, 2026-12-14).
    store.row = game(
        [
            {"t": "narration", "seat": "gm", "text": 'A lab door, blast-scorched. "Bridge."'},
            {"t": "narration", "seat": "gm", "text": '"Move."'},
            {"t": "narration", "seat": "gm", "text": "(The session ends here, at its budget.)"},
        ]
    )
    client.post("/api/rpg/games/3/pictures", json={})
    assert painter.asked[3]["words"] == "A lab door, blast-scorched."
    # Asked inside a framed scene, it is painted against that scene's own earlier pictures.
    store.row = game(
        [
            {"t": "narration", "seat": "gm", "text": "Before."},
            {"t": "scene", "number": 1, "title": "Dock"},
            {"t": "narration", "seat": "gm", "text": "The dock."},
        ]
    )
    client.post("/api/rpg/games/3/pictures", json={})
    assert painter.asked[4]["scene_from"] == 1


def test_picture_this_refusals(tmp_path: Path) -> None:
    store, painter = Store(), Painter(tmp_path)
    client = TestClient(app_with(store, painter))
    assert client.post("/api/rpg/games/4/pictures", json={}).status_code == 404
    store.row = game([{"t": "speech", "seat": "s1", "text": "Hi."}])
    assert client.post("/api/rpg/games/3/pictures", json={}).status_code == 422
    store.row = game()
    for error, status in (
        (PictureBusyError("busy"), 409),
        (PicturesUnavailableError("none"), 503),
        (LookupError("gone"), 404),
    ):
        painter.error = error
        assert client.post("/api/rpg/games/3/pictures", json={}).status_code == status
    painter.error = None
    store.rows = []  # the game was deleted as the row was read back
    assert client.post("/api/rpg/games/3/pictures", json={}).status_code == 404
    assert client.post("/api/rpg/games/3/pictures", json={"what": "x" * 601}).status_code == 422


def test_a_picture_is_served_only_once_painted_and_cached_by_its_own_url(tmp_path: Path) -> None:
    store, painter = Store(), Painter(tmp_path)
    client = TestClient(app_with(store, painter))
    assert client.get("/api/rpg/games/3/pictures/1/image").status_code == 404  # no file yet
    (tmp_path / KEY).write_bytes(b"RIFFxxxxWEBP")
    got = client.get(f"/api/rpg/games/3/pictures/1/image?v={KEY[:12]}")
    assert got.status_code == 200 and got.headers["content-type"] == "image/webp"
    assert "immutable" in got.headers["cache-control"]
    stale = client.get("/api/rpg/games/3/pictures/1/image")
    assert stale.headers["cache-control"] == "private, no-cache"
    assert client.get("/api/rpg/games/3/pictures/2/image").status_code == 404  # painting
    assert client.get("/api/rpg/games/3/pictures/9/image").status_code == 404


class Library:
    def __init__(self, broken: bool = False, missing: bool = False) -> None:
        self.broken, self.missing = broken, missing

    async def get(self, ctx: SessionContext, setting_id: str) -> Any:
        if self.broken:
            raise OSError("unreadable")
        if self.missing:
            raise NotFoundError("no such setting")
        built = load_settings()["kestrel_reach"]
        return replace(built, id=setting_id, art=Art(look="Frost on steel."))


def test_picture_this_carries_the_game_s_pack_look(tmp_path: Path) -> None:
    store, painter = Store(), Painter(tmp_path)
    app = app_with(store, painter)
    app.state.rpg_campaigns = SimpleNamespace(library=Library())
    client = TestClient(app)
    assert client.post("/api/rpg/games/3/pictures", json={"what": ""}).status_code == 202
    assert painter.asked[0]["look"] == "Frost on steel."
    # A pack that won't load paints in the house style alone, never not at all.
    app.state.rpg_campaigns = SimpleNamespace(library=Library(broken=True))
    assert client.post("/api/rpg/games/3/pictures", json={"what": ""}).status_code == 202
    assert painter.asked[1]["look"] == ""


def test_a_pack_s_art_progress_and_repaint_are_debug_only_and_never_its_words(
    tmp_path: Path,
) -> None:
    painter = Painter(tmp_path)
    app = app_with(Store(), painter)
    app.state.rpg_campaigns = SimpleNamespace(library=Library())
    client = TestClient(app)
    got = client.get("/api/debug/rpg/settings/death_station/art")
    assert got.status_code == 200
    # A place by its token, never its id: the id is the book's own words.
    assert got.json() == [
        {
            "kind": "place",
            "piece": place_token("death_station", "hub", "The hub's words."),
            "status": "ready",
            "reason": None,
        }
    ]
    assert client.post("/api/debug/rpg/settings/death_station/art/paint").status_code == 202
    assert painter.loaded == [("death_station", True)]
    # The owner's own routes have none of it, and a bad id is refused before any read.
    assert client.get("/api/rpg/settings/death_station/art").status_code == 404
    assert client.get("/api/debug/rpg/settings/Bad-Id/art").status_code == 422
    app.state.rpg_campaigns = SimpleNamespace(library=Library(missing=True))
    assert client.post("/api/debug/rpg/settings/gone/art/paint").status_code == 404
    painter.can = False
    assert client.post("/api/debug/rpg/settings/death_station/art/paint").status_code == 503
    painter.can = True
    del app.state.rpg_campaigns
    assert client.post("/api/debug/rpg/settings/gone/art/paint").status_code == 503
    denied = TestClient(app_with(Store(), painter, debug=False))
    assert denied.get("/api/debug/rpg/settings/death_station/art").status_code == 403
