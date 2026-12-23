"""The 304 and cache headers every blob route shares (docs/archive/MEDIA_CACHE_PLAN.md C1)."""

from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import Response
from fastapi.testclient import TestClient

from jbrain.api.blob_cache import IMMUTABLE, REVALIDATE, blob_file

SHA = "ab" * 32
TAG = f'"{SHA[:32]}"'


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    path = tmp_path / "blob"
    path.write_bytes(b"0123456789")
    app = FastAPI()

    @app.get("/fixed")
    async def fixed(request: Request) -> Response:
        return blob_file(request, path, SHA, media_type="image/png", immutable=True)

    @app.get("/changing")
    async def changing(request: Request) -> Response:
        return blob_file(
            request, path, SHA, media_type="audio/mpeg", immutable=False, filename="a.mp3"
        )

    return TestClient(app)


def test_a_fixed_blob_is_cached_for_good_under_its_sha(client: TestClient) -> None:
    resp = client.get("/fixed")
    assert resp.status_code == 200 and resp.content == b"0123456789"
    assert resp.headers["etag"] == TAG
    assert resp.headers["cache-control"] == IMMUTABLE
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_a_changing_blob_is_revalidated_and_keeps_its_filename(client: TestClient) -> None:
    resp = client.get("/changing")
    assert resp.headers["cache-control"] == REVALIDATE
    assert "a.mp3" in resp.headers["content-disposition"]


@pytest.mark.parametrize("sent", [TAG, f"W/{TAG}", f'"other", {TAG}', "*"])
def test_a_matching_tag_is_a_304_with_no_body(client: TestClient, sent: str) -> None:
    resp = client.get("/changing", headers={"If-None-Match": sent})
    assert resp.status_code == 304 and resp.content == b""
    assert resp.headers["etag"] == TAG
    assert resp.headers["cache-control"] == REVALIDATE
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_another_tag_gets_the_bytes(client: TestClient) -> None:
    resp = client.get("/fixed", headers={"If-None-Match": '"stale"'})
    assert resp.status_code == 200 and resp.content == b"0123456789"


def test_a_range_still_works(client: TestClient) -> None:
    resp = client.get("/fixed", headers={"Range": "bytes=2-4"})
    assert resp.status_code == 206 and resp.content == b"234"


def test_a_seek_that_names_the_sha_tag_still_gets_its_range(client: TestClient) -> None:
    # A video seek sends If-Range with the tag it holds; Starlette compares it to our ETag.
    resp = client.get("/changing", headers={"Range": "bytes=2-4", "If-Range": TAG})
    assert resp.status_code == 206 and resp.content == b"234"
    stale = client.get("/changing", headers={"Range": "bytes=2-4", "If-Range": '"old"'})
    assert stale.status_code == 200 and stale.content == b"0123456789"
