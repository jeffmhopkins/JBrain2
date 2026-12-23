"""Small versions of photos and videos (docs/archive/MEDIA_CACHE_PLAN.md C2): made once from the
blob, stored by its digest, refused for anything that isn't a picture, and the derived store's
paths kept inside its root."""

import asyncio
import io
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import Response
from fastapi.testclient import TestClient
from PIL import Image

from jbrain import media
from jbrain.api import small_versions
from jbrain.api.blob_cache import IMMUTABLE
from jbrain.api.small_versions import small_response
from jbrain.storage import DERIVED_DIR, FsBlobStore, FsDerivedStore


def _png(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 40, 40)).save(buf, format="PNG")
    return buf.getvalue()


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.blobs = FsBlobStore(tmp_path / "blobs")
        self.derived = FsDerivedStore(tmp_path / "derived")
        self.types: dict[str, str] = {}
        app = FastAPI()
        app.state.derived_store = self.derived

        @app.get("/small/{sha}/{width}")
        async def small(sha: str, width: int, request: Request) -> Response:
            return await small_response(request, self.blobs, sha, self.types[sha], width)

        self.client = TestClient(app)

    def add(self, data: bytes, media_type: str) -> str:
        sha = asyncio.run(self.blobs.put(data))
        self.types[sha] = media_type
        return sha


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    small_versions._unmakeable.clear()
    yield Rig(tmp_path)
    small_versions._unmakeable.clear()


def _size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as img:
        assert img.format == "WEBP"
        return img.size


def test_a_photo_shrinks_to_each_width_whole_and_uncropped(rig: Rig) -> None:
    # A long screenshot, five times as tall as wide: kept whole, not cut to the gallery's 3:1.
    sha = rig.add(_png(2000, 10000), "image/png")
    tile = rig.client.get(f"/small/{sha}/640")
    assert tile.status_code == 200 and tile.headers["content-type"] == "image/webp"
    assert _size(tile.content) == (640, 3200)
    assert tile.headers["cache-control"] == IMMUTABLE
    assert tile.headers["x-content-type-options"] == "nosniff"
    card = rig.client.get(f"/small/{sha}/1280")
    assert _size(card.content) == (1280, 6400)
    # Two sizes, two tags: a phone holding the tile is never handed it for the card.
    assert tile.headers["etag"] != card.headers["etag"]


def test_a_small_picture_is_never_upscaled(rig: Rig) -> None:
    sha = rig.add(_png(300, 200), "image/png")
    assert _size(rig.client.get(f"/small/{sha}/1280").content) == (300, 200)


def test_it_is_made_once_and_then_read_back(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = rig.add(_png(1600, 1200), "image/jpeg")
    first = rig.client.get(f"/small/{sha}/640").content
    assert asyncio.run(rig.derived.get(sha, "small-640")) == first

    def _never(*_a: object, **_k: object) -> bytes:
        raise AssertionError("made again")

    monkeypatch.setattr(small_versions, "gallery_thumbnail", _never)
    assert rig.client.get(f"/small/{sha}/640").content == first


def test_a_phone_that_has_it_gets_a_304(rig: Rig) -> None:
    sha = rig.add(_png(800, 600), "image/png")
    tag = rig.client.get(f"/small/{sha}/640").headers["etag"]
    again = rig.client.get(f"/small/{sha}/640", headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.content == b""


@pytest.mark.parametrize("media_type", ["application/pdf", "audio/mpeg", "text/plain"])
def test_a_file_that_is_not_a_picture_has_none(rig: Rig, media_type: str) -> None:
    sha = rig.add(b"%PDF-1.7 not a picture", media_type)
    assert rig.client.get(f"/small/{sha}/640").status_code == 404


def test_only_the_two_sizes_are_made(rig: Rig) -> None:
    sha = rig.add(_png(800, 600), "image/png")
    assert rig.client.get(f"/small/{sha}/641").status_code == 404
    assert rig.client.get(f"/small/{sha}/4000").status_code == 404


def test_bytes_that_will_not_decode_are_refused_without_trying_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha = rig.add(b"\x89PNG broken", "image/png")
    assert rig.client.get(f"/small/{sha}/640").status_code == 404
    calls: list[int] = []
    real = small_versions.gallery_thumbnail

    def _count(*a: object, **k: object) -> bytes | None:
        calls.append(1)
        return real(*a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(small_versions, "gallery_thumbnail", _count)
    assert rig.client.get(f"/small/{sha}/640").status_code == 404
    assert calls == []


@pytest.mark.skipif(not media.ffmpeg_available(), reason="ffmpeg not installed")
def test_a_video_gets_its_first_frame(rig: Rig, tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=1920x1080:rate=10"]
        + ["-pix_fmt", "yuv420p", str(clip)],
        check=True,
        capture_output=True,
    )
    sha = rig.add(clip.read_bytes(), "video/mp4")
    got = rig.client.get(f"/small/{sha}/640")
    assert got.status_code == 200
    assert _size(got.content) == (640, 360)


def test_a_video_ffmpeg_cannot_read_has_none(rig: Rig) -> None:
    sha = rig.add(b"\x00\x00\x00\x18ftypmp42 truncated", "video/mp4")
    assert rig.client.get(f"/small/{sha}/640").status_code == 404


def test_first_frame_without_ffmpeg_is_unavailable_not_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media, "ffmpeg_available", lambda: False)
    with pytest.raises(media.FrameUnavailable):
        asyncio.run(media.first_frame(Path("/nonexistent")))


def test_first_frame_scales_before_picking_and_reads_only_video_demuxers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[str]] = []

    async def _proc(cmd: list[str], *, timeout_s: float) -> tuple[int, bytes, bytes]:
        seen.append(cmd)
        return 0, b"jpeg", b""

    monkeypatch.setattr(media, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(media, "run_media_proc", _proc)
    assert asyncio.run(media.first_frame(Path("/v.mp4"))) == b"jpeg"
    cmd = seen[0]
    # The `thumbnail` filter holds 50 decoded frames: they must be small ones.
    assert cmd[cmd.index("-vf") + 1] == "scale='min(1280,iw)':-2,thumbnail=50"
    formats = cmd[cmd.index("-format_whitelist") + 1].split(",")
    assert "hls" not in formats and "concat" not in formats and "mp4" in formats
    assert cmd.index("-format_whitelist") < cmd.index("-i")


@pytest.mark.parametrize("error", [TimeoutError(), OSError("EMFILE")])
def test_a_busy_box_is_asked_again_not_remembered(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    sha = rig.add(b"\x00\x00\x00\x18ftypmp42", "video/mp4")

    async def _fails(cmd: list[str], *, timeout_s: float) -> tuple[int, bytes, bytes]:
        raise error

    monkeypatch.setattr(media, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(media, "run_media_proc", _fails)
    assert rig.client.get(f"/small/{sha}/640").status_code == 503
    assert small_versions._unmakeable == set()


@pytest.mark.skipif(not media.ffmpeg_available(), reason="ffmpeg not installed")
def test_a_playlist_posing_as_a_video_reads_nothing(rig: Rig, tmp_path: Path) -> None:
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"not for tiles")
    for body in (
        f"#EXTM3U\n#EXTINF:1,\nfile:{secret}\n#EXT-X-ENDLIST\n",
        f"ffconcat version 1.0\nfile '{secret}'\n",
    ):
        sha = rig.add(body.encode(), "video/mp4")
        assert rig.client.get(f"/small/{sha}/640").status_code == 404


def test_a_gif_keeps_its_animation(rig: Rig) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (800, 600)).save(buf, format="GIF")
    sha = rig.add(buf.getvalue(), "image/gif")
    assert rig.client.get(f"/small/{sha}/640").status_code == 404


def test_a_huge_file_called_a_picture_is_not_read(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(small_versions, "SMALL_MAX_SOURCE_BYTES", 100)
    sha = rig.add(_png(800, 600), "image/png")

    async def _never(_sha: str) -> bytes:
        raise AssertionError("read")

    monkeypatch.setattr(rig.blobs, "get", _never)
    assert rig.client.get(f"/small/{sha}/640").status_code == 404


def test_a_picture_in_a_rare_format_is_refused(rig: Rig) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (800, 600)).save(buf, format="PCX")
    sha = rig.add(buf.getvalue(), "image/x-pcx")
    assert rig.client.get(f"/small/{sha}/640").status_code == 404


def test_a_missing_blob_is_a_404_and_not_remembered(rig: Rig) -> None:
    sha = "ef" * 32
    rig.types[sha] = "image/png"
    assert rig.client.get(f"/small/{sha}/640").status_code == 404
    assert small_versions._unmakeable == set()


def test_deleting_a_blob_deletes_its_small_versions(tmp_path: Path) -> None:
    blobs = FsBlobStore(tmp_path)
    derived = FsDerivedStore(tmp_path / DERIVED_DIR)
    sha = asyncio.run(blobs.put(_png(800, 600)))
    other = asyncio.run(blobs.put(_png(801, 600)))
    for kind in ("small-640", "small-1280"):
        asyncio.run(derived.put(sha, kind, b"tile"))
    asyncio.run(derived.put(other, "small-640", b"other"))
    assert blobs.usage()[0] == 2
    assert asyncio.run(blobs.delete(sha)) is True
    assert asyncio.run(derived.get(sha, "small-640")) is None
    assert asyncio.run(derived.get(sha, "small-1280")) is None
    assert asyncio.run(derived.get(other, "small-640")) == b"other"


def test_with_no_store_it_still_answers(tmp_path: Path) -> None:
    small_versions._unmakeable.clear()
    rig = Rig(tmp_path)
    del rig.client.app.state.derived_store  # type: ignore[attr-defined]
    sha = rig.add(_png(800, 600), "image/png")
    assert rig.client.get(f"/small/{sha}/640").status_code == 200


@pytest.mark.parametrize(
    ("sha", "kind"),
    [("../" * 10 + "etc", "small-640"), ("ab" * 32, "../x"), ("AB" * 32, "small-640")],
)
def test_the_derived_store_keeps_its_paths_inside_its_root(
    tmp_path: Path, sha: str, kind: str
) -> None:
    store = FsDerivedStore(tmp_path)
    with pytest.raises(ValueError):
        asyncio.run(store.put(sha, kind, b"x"))
    with pytest.raises(ValueError):
        asyncio.run(store.get(sha, kind))


def test_the_derived_store_round_trips_and_misses_cleanly(tmp_path: Path) -> None:
    store = FsDerivedStore(tmp_path)
    sha = "cd" * 32
    assert asyncio.run(store.get(sha, "small-640")) is None
    asyncio.run(store.put(sha, "small-640", b"tile"))
    assert asyncio.run(store.get(sha, "small-640")) == b"tile"
    assert not list(tmp_path.rglob("*.tmp"))
