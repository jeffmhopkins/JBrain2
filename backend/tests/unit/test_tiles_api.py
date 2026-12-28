"""The basemap proxy endpoints: owner only (401 anonymous, 403 any other session), the
right media type on a hit, 404 on a miss or an unknown scheme."""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from jbrain.auth import keys, service
from jbrain.config import Settings
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakePrincipal

_PBF = b"\x1a\x02tile"


class FakeMapService:
    def __init__(self, data: bytes | None) -> None:
        self.data = data
        self.calls: list[tuple[object, ...]] = []

    async def style(self, scheme: str) -> bytes | None:
        self.calls.append(("style", scheme))
        return b'{"version": 8}' if self.data is not None else None

    async def vector(self, z: int, x: int, y: int) -> bytes | None:
        self.calls.append(("vector", z, x, y))
        return self.data

    async def relief(self, z: int, x: int, y: int) -> bytes | None:
        self.calls.append(("relief", z, x, y))
        return self.data

    async def glyphs(self, fontstack: str, glyph_range: str) -> bytes | None:
        self.calls.append(("glyphs", fontstack, glyph_range))
        return self.data

    async def sprite(self, path: str) -> bytes | None:
        self.calls.append(("sprite", path))
        return self.data


@pytest.fixture
def repo() -> FakeAuthRepo:
    return FakeAuthRepo()


@pytest.fixture
def tiles() -> FakeMapService:
    return FakeMapService(_PBF)


@pytest.fixture
def client(repo: FakeAuthRepo, tiles: FakeMapService) -> Iterator[TestClient]:
    settings = Settings(
        secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none"
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        app.state.auth_repo = repo
        app.state.map_service = tiles
        yield test_client


def login(client: TestClient, repo: FakeAuthRepo) -> None:
    key = asyncio.run(service.rotate_owner_key(repo))
    assert client.post("/api/auth/session", json={"owner_key": key}).status_code == 204


def login_guest(client: TestClient, repo: FakeAuthRepo) -> None:
    repo.principals.append(
        FakePrincipal(
            id="guest-1",
            kind="intake_link",
            key_hash=keys.hash_key("guest-secret"),
            label="guest",
        )
    )
    token = keys.generate_session_token()
    asyncio.run(repo.create_session("guest-1", keys.hash_token(token), "guest"))
    client.cookies.set("jbrain_session", token)


def test_tiles_require_a_session(client: TestClient, tiles: FakeMapService) -> None:
    # Anonymous (no cookie) is rejected — no upstream fetch for the unauthenticated.
    assert client.get("/api/tiles/v/5/1/1.pbf").status_code == 401
    assert client.get("/api/tiles/style/dark.json").status_code == 401
    assert tiles.calls == []


def test_a_guest_session_cannot_spend_the_map_proxy(
    client: TestClient, repo: FakeAuthRepo, tiles: FakeMapService
) -> None:
    login_guest(client, repo)
    assert client.get("/api/tiles/v/5/1/1.pbf").status_code == 403
    assert client.get("/api/tiles/fonts/Noto Sans Regular/0-255.pbf").status_code == 403
    assert tiles.calls == []


def test_the_style_is_json_per_scheme(
    client: TestClient, repo: FakeAuthRepo, tiles: FakeMapService
) -> None:
    login(client, repo)
    resp = client.get("/api/tiles/style/light.json")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/json"
    assert "max-age=86400" in resp.headers["cache-control"]
    assert tiles.calls == [("style", "light")]


def test_an_unknown_scheme_is_404(
    client: TestClient, repo: FakeAuthRepo, tiles: FakeMapService
) -> None:
    login(client, repo)
    assert client.get("/api/tiles/style/sepia.json").status_code == 404
    assert tiles.calls == []


@pytest.mark.parametrize(
    ("path", "media", "call"),
    [
        ("/api/tiles/v/5/1/2.pbf", "application/x-protobuf", ("vector", 5, 1, 2)),
        ("/api/tiles/relief/3/2/1.png", "image/png", ("relief", 3, 2, 1)),
        (
            "/api/tiles/fonts/Noto%20Sans%20Regular/0-255.pbf",
            "application/x-protobuf",
            ("glyphs", "Noto Sans Regular", "0-255"),
        ),
        ("/api/tiles/sprites/ofm_f384/ofm@2x.png", "image/png", ("sprite", "ofm_f384/ofm@2x.png")),
        (
            "/api/tiles/sprites/ofm_f384/ofm.json",
            "application/json",
            ("sprite", "ofm_f384/ofm.json"),
        ),
    ],
)
def test_assets_route_with_their_media_type(
    client: TestClient,
    repo: FakeAuthRepo,
    tiles: FakeMapService,
    path: str,
    media: str,
    call: tuple[object, ...],
) -> None:
    login(client, repo)
    resp = client.get(path)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == media
    assert "max-age=2592000" in resp.headers["cache-control"]
    assert resp.content == _PBF
    assert tiles.calls == [call]


def test_a_miss_is_404(client: TestClient, repo: FakeAuthRepo, tiles: FakeMapService) -> None:
    login(client, repo)
    tiles.data = None  # disabled / out of range / upstream failure
    assert client.get("/api/tiles/v/5/1/1.pbf").status_code == 404
    assert client.get("/api/tiles/style/dark.json").status_code == 404


def test_the_retired_raster_path_is_gone(client: TestClient, repo: FakeAuthRepo) -> None:
    login(client, repo)
    assert client.get("/api/tiles/dark/5/1/1.png").status_code == 404


@pytest.mark.parametrize("kind", ["intake_link"])
def test_a_share_or_intake_session_cannot_spend_the_map_proxy(
    client: TestClient, repo: FakeAuthRepo, tiles: FakeMapService, kind: str
) -> None:
    # Every fetch spends upstream requests and cache disk; only the owner gets it.
    repo.principals.append(FakePrincipal(id="p-x", kind=kind, key_hash="k", label="x"))
    asyncio.run(repo.create_session("p-x", keys.hash_token("tok-x"), "x"))
    resp = client.get("/api/tiles/v/5/1/1.pbf", headers={"cookie": "jbrain_session=tok-x"})
    assert resp.status_code == 403
    assert tiles.calls == []
