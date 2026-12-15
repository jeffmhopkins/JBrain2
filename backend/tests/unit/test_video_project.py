"""`jbrain.video.render.build_project`: the page and its manifest laid out as the v1 contract
fixes, every asset fetched through the BlobStore, the audio scripts first in the head when
there is a track, and a page that reaches for the internet refused before any sidecar."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from jbrain.video import render
from jbrain.video.render import (
    AUDIO_DATA_PATH,
    JB_AUDIO_PATH,
    VideoProjectError,
    build_project,
    inject_audio_scripts,
)

SCRIPTS = '<script src="audio/audio-data.js"></script><script src="vendor/jb-audio.js"></script>'


class MemBlobs:
    """An in-memory BlobStore: the store's contract, none of its disk."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.data[sha] = data
        return sha

    async def put_stream(self, chunks: AsyncIterator[bytes]) -> str:
        return await self.put(b"".join([c async for c in chunks]))

    async def get(self, sha256: str) -> bytes:
        if sha256 not in self.data:
            raise FileNotFoundError(sha256)
        return self.data[sha256]

    def path_for(self, sha256: str) -> Path:
        raise AssertionError("the render service never reads a blob by path")

    async def exists(self, sha256: str) -> bool:
        return sha256 in self.data

    async def delete(self, sha256: str) -> bool:
        return self.data.pop(sha256, None) is not None

    def usage(self) -> tuple[int, int]:
        return len(self.data), sum(len(d) for d in self.data.values())

    def free_bytes(self) -> int:
        return 1 << 40


async def _manifest(blobs: MemBlobs, *, track: bool = True) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "pictures": [{"name": "p1.jpg", "sha256": await blobs.put(b"jpeg"), "media_type": "x"}],
        "clips": [{"name": "c1.mp4", "sha256": await blobs.put(b"mp4"), "duration_s": 1.0}],
        "narration": [{"name": "n1.wav", "sha256": await blobs.put(b"wav"), "text": "hi"}],
        "track": None,
    }
    if track:
        manifest["track"] = {
            "name": "track.mp3",
            "sha256": await blobs.put(b"mp3"),
            "audio_data_sha256": await blobs.put(b"window.__audio={}"),
        }
    return manifest


PAGE = "<!doctype html><html><head><title>t</title><script src='vendor/gsap.min.js'></script>"
PAGE += "</head><body></body></html>"


async def test_a_project_with_a_track_has_the_contract_layout() -> None:
    blobs = MemBlobs()
    files = await build_project(PAGE, await _manifest(blobs), blobs, jb_audio=b"// jb")
    assert sorted(files) == sorted(
        [
            "index.html",
            "assets/p1.jpg",
            "assets/c1.mp4",
            "assets/n1.wav",
            "assets/track.mp3",
            AUDIO_DATA_PATH,
            JB_AUDIO_PATH,
        ]
    )
    assert files["assets/p1.jpg"] == b"jpeg" and files["assets/track.mp3"] == b"mp3"
    assert files[AUDIO_DATA_PATH] == b"window.__audio={}"
    assert files[JB_AUDIO_PATH] == b"// jb"
    page = files["index.html"].decode()
    # First in the head, before the page's own GSAP script.
    assert page.index(SCRIPTS) == page.index("<head>") + len("<head>")
    assert page.index(SCRIPTS) < page.index("gsap.min.js")
    # The sidecar adds GSAP itself; the api never ships it.
    assert "vendor/gsap.min.js" not in files


async def test_no_track_means_no_audio_scripts() -> None:
    blobs = MemBlobs()
    files = await build_project(PAGE, await _manifest(blobs, track=False), blobs)
    assert AUDIO_DATA_PATH not in files and JB_AUDIO_PATH not in files
    assert files["index.html"].decode() == PAGE


async def test_no_manifest_is_a_page_alone() -> None:
    assert await build_project(PAGE, None, MemBlobs()) == {"index.html": PAGE.encode()}


async def test_a_remote_reference_is_refused() -> None:
    page = '<html><head></head><body><img src="https://example.com/a.png"></body></html>'
    with pytest.raises(VideoProjectError, match="internet"):
        await build_project(page, None, MemBlobs())
    with pytest.raises(VideoProjectError, match="internet"):
        await build_project('<img src="//cdn.example.com/x.png">', None, MemBlobs())


async def test_an_svg_namespace_is_not_remote() -> None:
    page = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
    assert (await build_project(page, None, MemBlobs()))["index.html"] == page.encode()


@pytest.mark.parametrize("name", ["../x.jpg", "a/b.jpg", ".hidden", "", None, "x" * 200])
async def test_an_asset_name_that_is_not_a_plain_file_is_refused(name: object) -> None:
    blobs = MemBlobs()
    manifest = {"pictures": [{"name": name, "sha256": await blobs.put(b"x")}]}
    with pytest.raises(VideoProjectError, match="plain file name"):
        await build_project(PAGE, manifest, blobs)


async def test_two_assets_with_one_name_are_refused() -> None:
    blobs = MemBlobs()
    sha = await blobs.put(b"x")
    manifest = {"pictures": [{"name": "a.jpg", "sha256": sha}, {"name": "a.jpg", "sha256": sha}]}
    with pytest.raises(VideoProjectError, match="both named"):
        await build_project(PAGE, manifest, blobs)


async def test_a_missing_blob_says_which_asset() -> None:
    manifest = {"pictures": [{"name": "p1.jpg", "sha256": "0" * 64}]}
    with pytest.raises(VideoProjectError, match="asset p1.jpg is no longer stored"):
        await build_project(PAGE, manifest, MemBlobs())


async def test_a_track_without_audio_data_is_refused() -> None:
    blobs = MemBlobs()
    manifest = {"track": {"name": "t.mp3", "sha256": await blobs.put(b"mp3")}}
    with pytest.raises(VideoProjectError, match="audio data"):
        await build_project(PAGE, manifest, blobs, jb_audio=b"")


async def test_an_oversized_asset_or_page_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    blobs = MemBlobs()
    manifest = {"clips": [{"name": "c.mp4", "sha256": await blobs.put(b"12345")}]}
    monkeypatch.setattr(render, "MAX_ASSET_BYTES", 4)
    with pytest.raises(VideoProjectError, match="100 MB"):
        await build_project(PAGE, manifest, blobs)
    monkeypatch.setattr(render, "MAX_HTML_BYTES", 10)
    with pytest.raises(VideoProjectError, match="2 MB"):
        await build_project(PAGE, None, blobs)


@pytest.mark.parametrize("bad", [{"pictures": "p.jpg"}, {"clips": ["c.mp4"]}])
async def test_a_malformed_manifest_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(VideoProjectError):
        await build_project(PAGE, bad, MemBlobs())


def test_injection_lands_before_the_first_script_wherever_the_head_is() -> None:
    # A head with attributes.
    assert inject_audio_scripts('<head lang="en"><script>') == f'<head lang="en">{SCRIPTS}<script>'
    # A script before any head: the scripts still run first.
    assert inject_audio_scripts("<script>a</script><head>") == f"{SCRIPTS}<script>a</script><head>"
    # No head: just inside the root.
    assert inject_audio_scripts("<html><body>") == f"<html>{SCRIPTS}<body>"
    # Not even a root: at the start.
    assert inject_audio_scripts("<div>") == f"{SCRIPTS}<div>"
    # `<header>` is not a head.
    assert inject_audio_scripts("<header></header>") == f"{SCRIPTS}<header></header>"


def test_the_packaged_helper_is_refused_cleanly_when_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Missing:
        def joinpath(self, _name: str) -> _Missing:
            return self

        def read_bytes(self) -> bytes:
            raise FileNotFoundError("jb_audio.js")

    monkeypatch.setattr(render.importlib.resources, "files", lambda _pkg: _Missing())
    with pytest.raises(VideoProjectError, match="jb-audio helper"):
        render.jb_audio_js()
