"""The generated-image serving surface (GET /api/images/generated/{id}) with a stubbed repo + a
real FS blob store: owner auth required (401 unauth, 403 non-owner), the bytes round-trip with a
sniffed content-type, and a row the owner can't see — or a row whose blob is gone — is a 404.
The gallery's `/thumb` twin is held to the same gates and shrinks a render to a WebP tile.

The repo + session-maker are stubbed so the handler's owner-gate, RLS-scoped lookup, sniff, and
404 branches run without Postgres (the real RLS firewall is covered by the integration tests)."""

import asyncio
import io
from collections import OrderedDict
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from jbrain.api import images as images_api
from jbrain.api.deps import current_principal
from jbrain.auth import service as auth_service
from jbrain.auth.service import PrincipalInfo
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.media import GALLERY_THUMB_MAX_RATIO, GALLERY_THUMB_WIDTH, gallery_thumbnail
from jbrain.storage import FsBlobStore
from tests.unit.fakes import FakeAuthRepo

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


class _FakeSession:
    """A no-op stand-in for an AsyncSession: `begin()` and the GUC `execute()`s are accepted so
    `scoped_session` runs unchanged, but no real DB is touched (the stub repo ignores it)."""

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def begin(self) -> "_FakeSession":
        return self

    async def execute(self, *args: Any, **kwargs: Any) -> None:
        return None


class _FakeSessionMaker:
    def __call__(self) -> _FakeSession:
        return _FakeSession()


class StubGeneratedRepo:
    """Just `get`, keyed by id (the session is ignored — the real RLS firewall is integration-
    tested). `rows` maps image_id -> blob_sha256; an unknown id returns None like an out-of-scope
    row would under RLS. `sources` carries the optional edit source sha (NULL for a generate)."""

    def __init__(self) -> None:
        self.rows: dict[str, str] = {}
        self.sources: dict[str, str] = {}

    async def get(self, session: Any, image_id: str) -> Any | None:
        sha = self.rows.get(image_id)
        if sha is None:
            return None
        return SimpleNamespace(
            id=image_id, blob_sha256=sha, source_sha256=self.sources.get(image_id)
        )


def _make_app(tmp_path: Path) -> tuple[FastAPI, StubGeneratedRepo, FsBlobStore]:
    settings = Settings(
        secure_cookies=False,
        database_url="postgresql+asyncpg://nobody@localhost:1/none",
        blob_dir=str(tmp_path),
    )
    app = create_app(settings)
    return app, StubGeneratedRepo(), FsBlobStore(tmp_path)


@pytest.fixture
def api(tmp_path: Path) -> Iterator[tuple[TestClient, StubGeneratedRepo, FsBlobStore]]:
    app, repo, blobs = _make_app(tmp_path)
    with TestClient(app) as client:
        app.state.auth_repo = FakeAuthRepo()
        app.state.generated_image_repo = repo
        app.state.blob_store = blobs
        app.state.session_maker = _FakeSessionMaker()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        assert (
            client.post(
                "/api/auth/session", json={"owner_key": key, "device_label": "t"}
            ).status_code
            == 204
        )
        yield client, repo, blobs


def test_serve_requires_auth(tmp_path: Path) -> None:
    app, _, _ = _make_app(tmp_path)
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/images/generated/img-1").status_code == 401


def test_serve_is_owner_only(api: tuple[TestClient, StubGeneratedRepo, FsBlobStore]) -> None:
    # A non-owner (capability) principal is refused at the OwnerDep gate before any lookup.
    client, repo, blobs = api
    sha = asyncio.run(blobs.put(PNG))
    repo.rows["img-1"] = sha
    app = cast(FastAPI, client.app)
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id="cap-1", kind="capability_token", label="agent"
    )
    try:
        assert client.get("/api/images/generated/img-1").status_code == 403
    finally:
        app.dependency_overrides.pop(current_principal, None)


def test_owner_get_round_trips_with_sniffed_type(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    client, repo, blobs = api
    repo.rows["png-1"] = asyncio.run(blobs.put(PNG))
    repo.rows["jpg-1"] = asyncio.run(blobs.put(JPEG))

    png = client.get("/api/images/generated/png-1")
    assert png.status_code == 200
    assert png.headers["content-type"] == "image/png"
    assert png.content == PNG

    # The media type is sniffed per blob, not a stored content-type.
    jpg = client.get("/api/images/generated/jpg-1")
    assert jpg.status_code == 200
    assert jpg.headers["content-type"] == "image/jpeg"
    assert jpg.content == JPEG


def test_unknown_id_is_404(api: tuple[TestClient, StubGeneratedRepo, FsBlobStore]) -> None:
    # An out-of-scope/missing row is hidden by RLS, so the handler sees None → a clean 404.
    client, _, _ = api
    assert client.get("/api/images/generated/ghost").status_code == 404


def test_missing_blob_is_404(api: tuple[TestClient, StubGeneratedRepo, FsBlobStore]) -> None:
    # The row points at a sha whose bytes are gone (e.g. partial restore) → 404, not 500.
    client, repo, _ = api
    repo.rows["img-1"] = "0" * 64
    assert client.get("/api/images/generated/img-1").status_code == 404


def test_source_requires_auth(tmp_path: Path) -> None:
    app, _, _ = _make_app(tmp_path)
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/images/generated/img-1/source").status_code == 401


def test_source_is_owner_only(api: tuple[TestClient, StubGeneratedRepo, FsBlobStore]) -> None:
    # A non-owner (capability) principal is refused at the OwnerDep gate before any lookup.
    client, repo, blobs = api
    repo.rows["edit-1"] = asyncio.run(blobs.put(PNG))
    repo.sources["edit-1"] = asyncio.run(blobs.put(JPEG))
    app = cast(FastAPI, client.app)
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id="cap-1", kind="capability_token", label="agent"
    )
    try:
        assert client.get("/api/images/generated/edit-1/source").status_code == 403
    finally:
        app.dependency_overrides.pop(current_principal, None)


def test_owner_get_source_serves_source_bytes(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    # An edit row: /source streams the SOURCE ("before") blob with its own sniffed type — the
    # result blob is PNG, the source is JPEG, so a mix-up would be visible in both fields.
    client, repo, blobs = api
    repo.rows["edit-1"] = asyncio.run(blobs.put(PNG))
    repo.sources["edit-1"] = asyncio.run(blobs.put(JPEG))

    src = client.get("/api/images/generated/edit-1/source")
    assert src.status_code == 200
    assert src.headers["content-type"] == "image/jpeg"
    assert src.content == JPEG


def test_source_404_when_generate_has_no_source(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    # A generate row has source_sha256 = NULL → no "before" image → a clean 404.
    client, repo, blobs = api
    repo.rows["gen-1"] = asyncio.run(blobs.put(PNG))
    assert client.get("/api/images/generated/gen-1/source").status_code == 404


def test_source_404_unknown_id(api: tuple[TestClient, StubGeneratedRepo, FsBlobStore]) -> None:
    # An out-of-scope/missing row is hidden by RLS, so the handler sees None → a clean 404.
    client, _, _ = api
    assert client.get("/api/images/generated/ghost/source").status_code == 404


def test_source_404_when_source_blob_missing(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    # The row records a source sha whose bytes are gone → 404, not 500.
    client, repo, blobs = api
    repo.rows["edit-1"] = asyncio.run(blobs.put(PNG))
    repo.sources["edit-1"] = "0" * 64
    assert client.get("/api/images/generated/edit-1/source").status_code == 404


def _real_png(width: int, height: int, mode: str = "RGB") -> bytes:
    buf = io.BytesIO()
    # Half transparent in RGBA: an all-opaque alpha is one the encoder may rightly drop.
    img = Image.new(mode, (width, height), "teal")
    if mode == "RGBA":
        img.paste((0, 0, 0, 0), (0, 0, width // 2, height))
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_full_size_and_source_may_be_cached_by_the_phone(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    # A row's bytes never change, so the gallery need not download them again on reopen; and
    # `private` keeps owner-only bytes out of any shared cache on the way.
    client, repo, blobs = api
    repo.rows["edit-1"] = asyncio.run(blobs.put(PNG))
    repo.sources["edit-1"] = asyncio.run(blobs.put(JPEG))
    for url in ("/api/images/generated/edit-1", "/api/images/generated/edit-1/source"):
        resp = client.get(url)
        assert resp.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert resp.headers["x-content-type-options"] == "nosniff"


def test_thumb_requires_auth(tmp_path: Path) -> None:
    app, _, _ = _make_app(tmp_path)
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/images/generated/img-1/thumb").status_code == 401


def test_thumb_is_owner_only(api: tuple[TestClient, StubGeneratedRepo, FsBlobStore]) -> None:
    client, repo, blobs = api
    repo.rows["img-1"] = asyncio.run(blobs.put(_real_png(800, 600)))
    app = cast(FastAPI, client.app)
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id="cap-1", kind="capability_token", label="agent"
    )
    try:
        assert client.get("/api/images/generated/img-1/thumb").status_code == 403
    finally:
        app.dependency_overrides.pop(current_principal, None)


def test_thumb_404s_like_the_full_image(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    client, repo, _ = api
    assert client.get("/api/images/generated/ghost/thumb").status_code == 404
    repo.rows["img-1"] = "0" * 64
    assert client.get("/api/images/generated/img-1/thumb").status_code == 404


def test_thumb_shrinks_a_big_render_to_a_webp_tile(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    client, repo, blobs = api
    big = _real_png(3200, 1800)
    repo.rows["big-1"] = asyncio.run(blobs.put(big))

    resp = client.get("/api/images/generated/big-1/thumb")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/webp"
    assert resp.headers["cache-control"] == "private, max-age=31536000, immutable"
    with Image.open(io.BytesIO(resp.content)) as img:
        assert img.format == "WEBP"
        assert img.size == (GALLERY_THUMB_WIDTH, 360)

    # A second ask is served from the cache: the same bytes, no second encode.
    again = client.get("/api/images/generated/big-1/thumb")
    assert again.content == resp.content


def test_thumb_never_upscales_and_keeps_transparency(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    client, repo, blobs = api
    repo.rows["small-1"] = asyncio.run(blobs.put(_real_png(200, 100, "RGBA")))
    resp = client.get("/api/images/generated/small-1/thumb")
    with Image.open(io.BytesIO(resp.content)) as img:
        assert img.size == (200, 100)
        assert img.mode == "RGBA"


def test_thumb_crops_a_very_tall_capture_to_its_top(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    # A full-page capture keeps full tile width and shows its top 3:1, so one tile can't fill
    # the screen (shrinking it instead would leave a blurry sliver just as tall).
    client, repo, blobs = api
    repo.rows["tall-1"] = asyncio.run(blobs.put(_real_png(1000, 8000)))
    resp = client.get("/api/images/generated/tall-1/thumb")
    with Image.open(io.BytesIO(resp.content)) as img:
        assert img.size == (GALLERY_THUMB_WIDTH, GALLERY_THUMB_WIDTH * GALLERY_THUMB_MAX_RATIO)


def test_thumb_is_encoded_once_then_served_from_memory(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, blobs = api
    calls: list[int] = []
    real = images_api.gallery_thumbnail

    def counting(data: bytes) -> bytes | None:
        calls.append(len(data))
        return real(data)

    monkeypatch.setattr(images_api, "gallery_thumbnail", counting)
    repo.rows["once-1"] = asyncio.run(blobs.put(_real_png(1500, 900)))
    first = client.get("/api/images/generated/once-1/thumb")
    second = client.get("/api/images/generated/once-1/thumb")
    assert first.content == second.content
    assert len(calls) == 1


def test_an_undecodable_blob_is_not_decoded_again_on_retry(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A tile retries a failure several times; each retry must not re-read and re-fail the blob.
    client, repo, blobs = api
    calls: list[int] = []
    monkeypatch.setattr(images_api, "gallery_thumbnail", lambda data: calls.append(1))
    repo.rows["odd-2"] = asyncio.run(blobs.put(b"not an image at all, odd-2"))
    for _ in range(3):
        assert client.get("/api/images/generated/odd-2/thumb").status_code == 200
    assert len(calls) == 1


def test_thumb_cache_evicts_oldest_past_its_byte_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(images_api, "_THUMB_CACHE_BYTES", 10)
    monkeypatch.setattr(images_api, "_thumb_cache", OrderedDict())
    monkeypatch.setattr(images_api, "_thumb_cache_size", 0)
    images_api._thumb_remember("a", b"12345")
    images_api._thumb_remember("b", b"12345")
    assert images_api._thumb_cached("a") == b"12345"  # now the most recent
    images_api._thumb_remember("c", b"12345")
    assert images_api._thumb_cached("b") is None
    assert images_api._thumb_cached("a") == b"12345"
    assert images_api._thumb_cache_size == 10


def test_gallery_thumbnail_refuses_a_huge_picture_before_decoding() -> None:
    assert gallery_thumbnail(_real_png(400, 300), max_pixels=100_000) is None
    assert gallery_thumbnail(_real_png(300, 300), max_pixels=100_000) is not None


def test_gallery_thumbnail_turns_a_photo_upright() -> None:
    # A phone photo stored sideways with an EXIF orientation tag: the browser shows the full
    # image upright, so the tile must be upright too.
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90° clockwise to view
    Image.new("RGB", (800, 400), "teal").save(buf, format="JPEG", exif=exif)
    thumb = gallery_thumbnail(buf.getvalue())
    assert thumb is not None
    with Image.open(io.BytesIO(thumb)) as img:
        assert img.size == (400, 800)


def test_thumb_of_undecodable_bytes_serves_the_original(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    # PNG is only a PNG header: a tile shows whatever the full image would, never a 500.
    client, repo, blobs = api
    repo.rows["odd-1"] = asyncio.run(blobs.put(PNG))
    resp = client.get("/api/images/generated/odd-1/thumb")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.content == PNG


def test_small_is_owner_gated_uncropped_and_404s_like_the_full_image(
    api: tuple[TestClient, StubGeneratedRepo, FsBlobStore],
) -> None:
    client, repo, blobs = api
    buf = io.BytesIO()
    Image.new("RGB", (1024, 4096), (5, 5, 5)).save(buf, format="PNG")
    repo.rows["tall"] = asyncio.run(blobs.put(buf.getvalue()))
    got = client.get("/api/images/generated/tall/small/640")
    assert got.status_code == 200 and got.headers["content-type"] == "image/webp"
    # The gallery's /thumb crops to 3:1; the chat's small version keeps the whole render.
    with Image.open(io.BytesIO(got.content)) as img:
        assert img.size == (640, 2560)
    assert client.get("/api/images/generated/ghost/small/640").status_code == 404
    app = cast(FastAPI, client.app)
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id="cap-1", kind="capability_token", label="agent"
    )
    try:
        assert client.get("/api/images/generated/tall/small/640").status_code == 403
    finally:
        app.dependency_overrides.pop(current_principal, None)
