"""`jbrain.video.render.build_project`: the page and its manifest laid out as the v1 contract
fixes, every asset fetched through the BlobStore, the audio scripts first in the head when
there is a track, the jb-fx library always, and a page that reaches for the internet refused
before any sidecar."""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from jbrain.video import audio_data, page_root, puppets, render
from jbrain.video.recipes import with_track
from jbrain.video.render import (
    AUDIO_DATA_PATH,
    JB_AUDIO_PATH,
    JB_FX_PATH,
    VideoProjectError,
    build_project,
    inject_audio_scripts,
)

SCRIPTS = '<script src="audio/audio-data.js"></script><script src="vendor/jb-audio.js"></script>'


class MemBlobs:
    """A BlobStore whose reads come from memory, counted, and whose `path_for` holds the same
    bytes: the service stats it, and ffmpeg measures stored audio from it."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.reads: list[str] = []
        self._dir = tempfile.TemporaryDirectory()

    async def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.data[sha] = data
        path = self.path_for(sha)
        # The real bytes: ffmpeg reads stored audio from its file (the mix's loudness).
        path.write_bytes(data)
        return sha

    async def put_stream(self, chunks: AsyncIterator[bytes]) -> str:
        return await self.put(b"".join([c async for c in chunks]))

    async def get(self, sha256: str) -> bytes:
        if sha256 not in self.data:
            raise FileNotFoundError(sha256)
        self.reads.append(sha256)
        return self.data[sha256]

    def path_for(self, sha256: str) -> Path:
        return Path(self._dir.name) / sha256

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
    files = await build_project(
        PAGE, await _manifest(blobs), blobs, jb_audio=b"// jb", jb_fx=b"// fx"
    )
    assert sorted(files) == sorted(
        [
            "index.html",
            "assets/p1.jpg",
            "assets/c1.mp4",
            "assets/n1.wav",
            "assets/track.mp3",
            AUDIO_DATA_PATH,
            JB_AUDIO_PATH,
            JB_FX_PATH,
        ]
    )
    assert files["assets/p1.jpg"] == b"jpeg" and files["assets/track.mp3"] == b"mp3"
    assert files[AUDIO_DATA_PATH] == b"window.__audio={}"
    assert files[JB_AUDIO_PATH] == b"// jb" and files[JB_FX_PATH] == b"// fx"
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


async def test_no_manifest_is_a_page_and_the_fx_library() -> None:
    files = await build_project(PAGE, None, MemBlobs())
    assert files == {"index.html": PAGE.encode(), JB_FX_PATH: audio_data.jb_fx_js()}


async def test_a_page_with_a_puppet_ships_the_puppet_helper() -> None:
    page = PAGE.replace("</head>", '<script src="vendor/jb-puppet.js"></script></head>')
    files = await build_project(page, None, MemBlobs())
    assert files["vendor/jb-puppet.js"] == puppets.jb_puppet_js()
    assert "vendor/jb-puppet.js" not in await build_project(PAGE, None, MemBlobs())


async def test_the_fx_library_ships_without_a_track_and_is_never_injected() -> None:
    blobs = MemBlobs()
    files = await build_project(PAGE, await _manifest(blobs, track=False), blobs, jb_fx=b"// fx")
    assert files[JB_FX_PATH] == b"// fx"
    # A page loads it with its own script tag, after GSAP, when it wants it.
    assert "jb-fx" not in files["index.html"].decode()


async def test_the_packaged_fx_library_is_refused_cleanly_when_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _missing() -> bytes:
        raise FileNotFoundError("jb_fx.js")

    monkeypatch.setattr(render, "jb_fx_js", _missing)
    with pytest.raises(VideoProjectError, match="jb-fx helper library"):
        await build_project(PAGE, None, MemBlobs())


async def test_a_remote_reference_is_refused() -> None:
    page = '<html><head></head><body><img src="https://example.com/a.png"></body></html>'
    with pytest.raises(VideoProjectError, match="internet"):
        await build_project(page, None, MemBlobs())
    with pytest.raises(VideoProjectError, match="internet"):
        await build_project('<img src="//cdn.example.com/x.png">', None, MemBlobs())


async def test_a_page_longer_than_any_video_is_refused_with_its_length() -> None:
    """The sidecar 413s past 900 s; refused here first, with the number, it never reaches
    the lint that used to say only "try again in a moment"."""
    page = "<div data-composition-id='m' data-duration='1200'></div>"
    with pytest.raises(VideoProjectError, match=r"declares data-duration 1200 s.*at most 900 s"):
        await render.check_project(page, None, MemBlobs())
    await render.check_project(page.replace("1200", "900"), None, MemBlobs())


@pytest.mark.parametrize("size", ["1081' data-height='1920", "1080' data-height='1919"])
async def test_an_odd_frame_side_is_refused(size: str) -> None:
    page = f"<div data-composition-id='m' data-width='{size}'></div>"
    with pytest.raises(VideoProjectError, match="both sides even"):
        await render.check_project(page, None, MemBlobs())


async def test_the_built_page_states_its_root_as_the_sidecar_reads_it() -> None:
    files = await build_project(SILENT, None, MemBlobs(), jb_fx=b"")
    page = files["index.html"].decode()
    assert '<div data-composition-id="main" data-duration="70" data-width="1920"' in page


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


async def test_the_packaged_helper_is_refused_cleanly_when_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _missing() -> bytes:
        raise FileNotFoundError("jb_audio.js")

    blobs = MemBlobs()
    manifest = await _manifest(blobs)
    monkeypatch.setattr(render, "jb_audio_js", _missing)
    with pytest.raises(VideoProjectError, match="jb-audio helper"):
        await build_project(PAGE, manifest, blobs)


def test_the_helper_and_its_paths_are_audio_datas_own() -> None:
    assert render.jb_audio_js is audio_data.jb_audio_js
    assert AUDIO_DATA_PATH is audio_data.AUDIO_DATA_PATH
    assert JB_AUDIO_PATH is audio_data.JB_AUDIO_PATH
    assert render.jb_fx_js is audio_data.jb_fx_js
    assert JB_FX_PATH is audio_data.JB_FX_PATH


async def test_too_many_assets_are_refused_before_any_is_read() -> None:
    blobs = MemBlobs()
    sha = await blobs.put(b"x")
    pictures = [{"name": f"p{i}.jpg", "sha256": sha} for i in range(render.MAX_ENTRIES + 1)]
    with pytest.raises(VideoProjectError, match=f"at most {render.MAX_ENTRIES} assets"):
        await build_project(PAGE, {"pictures": pictures}, blobs)
    assert blobs.reads == []


async def test_an_oversized_asset_is_refused_by_its_size_not_its_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blobs = MemBlobs()
    manifest = {"clips": [{"name": "c.mp4", "sha256": await blobs.put(b"12345")}]}
    monkeypatch.setattr(render, "MAX_ASSET_BYTES", 4)
    with pytest.raises(VideoProjectError, match="asset c.mp4 is over 100 MB"):
        await build_project(PAGE, manifest, blobs)
    assert blobs.reads == []


async def test_a_project_over_a_gigabyte_is_refused_before_it_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blobs = MemBlobs()
    pictures = [
        {"name": "a.jpg", "sha256": await blobs.put(b"aaaa")},
        {"name": "b.jpg", "sha256": await blobs.put(b"bbbb")},
    ]
    monkeypatch.setattr(render, "MAX_PROJECT_BYTES", 6)
    with pytest.raises(VideoProjectError, match="over 1 GB"):
        await build_project(PAGE, {"pictures": pictures}, blobs)
    assert blobs.reads == []


async def test_a_sha_that_is_not_a_digest_is_never_stat_by_path() -> None:
    blobs = MemBlobs()
    manifest = {"pictures": [{"name": "p.jpg", "sha256": "../../etc/passwd"}]}
    with pytest.raises(VideoProjectError, match="no longer stored"):
        await build_project(PAGE, manifest, blobs)


@pytest.mark.parametrize(
    ("page", "seconds"),
    [
        ('<div data-composition-id="m" data-duration="10"></div>', 10.0),
        ('<div data-duration="12.5" data-composition-id="m"></div>', 12.5),
        ("<div></div>", 60.0),
        ('<div data-composition-id="m" data-duration="36000"></div>', 900.0),
    ],
)
def test_the_follow_limit_is_the_sidecars_own_plus_a_margin(page: str, seconds: float) -> None:
    assert render.follow_limit_for(page) == 300 + 20 * seconds + render.FOLLOW_MARGIN_S


SILENT = (
    "<!doctype html><html><head></head><body><div id='root' data-composition-id='main'"
    " data-start='0' data-duration='70' data-width='1920' data-height='1080'></div></body></html>"
)


@pytest.mark.parametrize(
    ("track_s", "plays", "again"), [(75.0, "70", False), (60.0, "60", True), (70.0, "70", False)]
)
async def test_a_page_with_no_audio_gets_the_chats_track(
    track_s: float, plays: str, again: bool
) -> None:
    # A song video's hand-written page left its <audio> out and rendered mute on the box.
    blobs = MemBlobs()
    manifest = await _manifest(blobs)
    manifest["track"]["duration_s"] = track_s
    files = await build_project(SILENT, manifest, blobs, jb_audio=b"", jb_fx=b"")
    page = files["index.html"].decode()
    root = page_root.find_root(page)
    assert root is not None
    root_end = root.end
    assert page[root_end:].startswith('<audio id="track" src="assets/track.mp3"')
    assert f'data-start="0" data-duration="{plays}" data-volume="1"' in page
    # A track shorter than the page plays again (the mix crossfades the join); the play the
    # page's end cuts short fades out, and a track that ends with the page needs no fade.
    assert ('id="track2"' in page) is again
    assert ("data-fade-out" in page) is (track_s != 70.0)


@pytest.mark.parametrize(
    "audio",
    [
        "<audio id='a' src='assets/n1.wav' data-start='0' data-duration='2'></audio>",
        "<video src='assets/track.mp3'></video>",
    ],
)
async def test_a_page_that_plays_its_own_audio_is_left_alone(audio: str) -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs)
    manifest["track"]["duration_s"] = 30.0
    page = SILENT.replace("</div>", audio + "</div>")
    assert with_track(page, manifest) == (page, False)


async def test_no_track_or_no_root_adds_nothing() -> None:
    blobs = MemBlobs()
    assert with_track(SILENT, await _manifest(blobs, track=False)) == (SILENT, False)
    assert with_track(SILENT, None) == (SILENT, False)
    assert with_track(PAGE, await _manifest(blobs)) == (PAGE, False)


@pytest.mark.parametrize(
    "head",
    [
        "<template><div data-composition-id='s' data-duration='3'></div></template>",
        "<!-- <div data-composition-id='old' data-duration='3'> -->",
    ],
)
async def test_the_track_lands_in_the_shown_root_not_a_template_or_comment(head: str) -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs)
    manifest["track"]["duration_s"] = 75.0
    page, added = with_track(SILENT.replace("<head>", "<head>" + head), manifest)
    assert added
    assert page.index('<audio id="track"') > page.index("data-height='1080'>")
    assert 'data-duration="70"' in page


@pytest.mark.parametrize(("attr", "plays"), [('" 60 "', "60"), ('".5"', "0.5")])
async def test_a_loosely_written_root_length_still_bounds_the_track(attr: str, plays: str) -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs)
    manifest["track"]["duration_s"] = 80.0
    root = SILENT.replace("data-duration='70'", f"data-duration={attr}").replace("'", '"')
    page, added = with_track(root, manifest)
    assert added and f'data-duration="{plays}" data-volume="1"' in page


async def test_injection_is_idempotent_and_needs_some_length() -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs)
    manifest["track"]["duration_s"] = 75.0
    once, _ = with_track(SILENT, manifest)
    assert with_track(once, manifest) == (once, False)
    # No track length and no root length: nothing sensible to play, so nothing is added.
    del manifest["track"]["duration_s"]
    bare = SILENT.replace(" data-duration='70'", "")
    assert with_track(bare, manifest) == (bare, False)


async def test_a_data_shots_list_is_filled_with_one_shot_per_picture() -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs, track=False)
    manifest["pictures"].append({"name": "p2.png", "sha256": await blobs.put(b"png")})
    page = '<div id="shots" class="x" data-shots = " p1.jpg  p2.png p1.jpg"></div><p>after</p>'
    html = (await build_project(page, manifest, blobs))["index.html"].decode()
    srcs = [m.split('"')[0] for m in html.split('<img src="')[1:]]
    assert srcs == ["assets/p1.jpg", "assets/p2.png", "assets/p1.jpg"]
    assert html.startswith('<div id="shots" class="x" data-shots = ')
    assert html.count('class="jbfx-shot"') == 3 and html.endswith("</div><p>after</p>")


@pytest.mark.parametrize(
    ("listed", "says"),
    [
        ("'p1.jpg p9.png'", "data-shots names p9.png"),
        ('"c1.mp4"', "names c1.mp4"),
        ("'  '", "no pict"),
        ("p1.jpg", "in quotes"),
    ],
)
async def test_a_data_shots_list_names_only_the_video_s_pictures(listed: str, says: str) -> None:
    blobs = MemBlobs()
    with pytest.raises(VideoProjectError, match=says):
        await build_project(
            f"<div data-shots={listed}></div>", await _manifest(blobs, track=False), blobs
        )


async def test_pictures_marked_for_depth_get_a_map_and_a_hidden_loader() -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs, track=False)
    manifest["pictures"].append({"name": "p2.png", "sha256": await blobs.put(b"png2")})
    asked: list[bytes] = []

    async def depth(data: bytes) -> bytes:
        asked.append(data)
        return b"\x89PNGmap:" + data

    page = (
        "<body><div id='s' data-depth data-shots='p1.jpg p2.png'></div>"
        "<img src='assets/p1.jpg' data-depth=''><img src='assets/p2.png'></body>"
    )
    files = await build_project(page, manifest, blobs, depth=depth)
    html = files["index.html"].decode()
    # One map per picture however often it is marked, under a folder no asset name can reach.
    assert len(asked) == 2
    assert files["assets/_depth/p1.jpg.png"].startswith(b"\x89PNGmap:")
    assert html.count('data-depth="assets/_depth/p1.jpg.png"') == 2
    assert html.count('data-depth="assets/_depth/p2.png.png"') == 1
    # The unmarked picture stays unmarked; the loaders sit at the end of the body.
    assert "<img src='assets/p2.png'>" in html
    assert html.endswith(
        '<img data-depth-map="assets/_depth/p1.jpg.png" src="assets/_depth/p1.jpg.png" alt=""'
        ' style="display:none"><img data-depth-map="assets/_depth/p2.png.png"'
        ' src="assets/_depth/p2.png.png" alt="" style="display:none"></body>'
    )


async def test_a_depth_map_that_fails_leaves_its_picture_flat() -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs, track=False)
    manifest["pictures"].append({"name": "p2.png", "sha256": await blobs.put(b"png2")})

    async def depth(data: bytes) -> bytes:
        if data == b"png2":
            raise RuntimeError("sidecar down")
        return b"\x89PNG"

    page = '<img src="assets/p1.jpg" data-depth><img src="assets/p2.png" data-depth>'
    files = await build_project(page, manifest, blobs, depth=depth)
    html = files["index.html"].decode()
    assert '<img src="assets/p2.png" data-depth>' in html
    assert "assets/_depth/p2.png.png" not in files
    assert html.endswith('src="assets/_depth/p1.jpg.png" alt="" style="display:none">')
    # With no depth maker at all, the page is left exactly as written.
    flat = await build_project(page, manifest, blobs)
    assert flat["index.html"].decode() == page
    assert not [p for p in flat if p.startswith("assets/_depth/")]


async def test_depth_maps_are_capped_per_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "MAX_DEPTH_MAPS", 1)
    blobs = MemBlobs()
    manifest = await _manifest(blobs, track=False)
    manifest["pictures"].append({"name": "p2.png", "sha256": await blobs.put(b"png2")})

    async def depth(data: bytes) -> bytes:
        return b"\x89PNG"

    page = '<img src="assets/p1.jpg" data-depth><img src="assets/p2.png" data-depth>'
    files = await build_project(page, manifest, blobs, depth=depth)
    assert [p for p in files if p.startswith("assets/_depth/")] == ["assets/_depth/p1.jpg.png"]


async def test_depth_marks_are_read_as_attributes_and_only_on_pictures() -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs, track=False)
    asked: list[bytes] = []

    async def depth(data: bytes) -> bytes:
        asked.append(data)
        return b"\x89PNG"

    narration = manifest["clips"][0]["name"]
    page = (
        '<img alt="a data-depth b" src="assets/p1.jpg">'
        f"<img data-depth src='assets/{narration}'>"
        '<img\nsrc="assets/p1.jpg"\ndata-depth=near>'
    )
    html = (await build_project(page, manifest, blobs, depth=depth))["index.html"].decode()
    # The alt's words are not a mark, a clip is not a picture, and an unquoted mark counts.
    assert len(asked) == 1
    assert '<img alt="a data-depth b" src="assets/p1.jpg">' in html
    assert f"<img data-depth src='assets/{narration}'>" in html
    assert '<img\nsrc="assets/p1.jpg" data-depth="assets/_depth/p1.jpg.png">' in html


async def test_a_stuck_depth_maker_stops_after_the_first_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(render, "DEPTH_DEADLINE_S", 0.05)
    blobs = MemBlobs()
    manifest = await _manifest(blobs, track=False)
    manifest["pictures"].append({"name": "p2.png", "sha256": await blobs.put(b"png2")})
    asked: list[bytes] = []

    async def depth(data: bytes) -> bytes:
        asked.append(data)
        await asyncio.sleep(5)
        return b"\x89PNG"

    page = '<img src="assets/p1.jpg" data-depth><img src="assets/p2.png" data-depth>'
    files = await build_project(page, manifest, blobs, depth=depth)
    assert len(asked) == 1
    assert files["index.html"].decode() == page


async def test_an_oversized_picture_is_not_sent_for_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "MAX_DEPTH_BYTES", 2)
    blobs = MemBlobs()
    manifest = await _manifest(blobs, track=False)

    async def depth(data: bytes) -> bytes:
        raise AssertionError("not asked")

    page = '<img src="assets/p1.jpg" data-depth>'
    assert (await build_project(page, manifest, blobs, depth=depth))["index.html"] == page.encode()


async def test_songs_after_the_track_are_in_the_project_and_cross_on_their_bars() -> None:
    blobs = MemBlobs()
    manifest = await _manifest(blobs)
    manifest["more_tracks"] = [
        {
            "name": "track2.flac",
            "sha256": await blobs.put(b"flac"),
            "downbeats": [0.5, 2.5, 4.5],
            "beats": [0.5, 1.0, 1.5],
            "downbeat_confidence": 0.9,
        }
    ]
    files = await build_project(PAGE, manifest, blobs, jb_audio=b"", jb_fx=b"")
    assert files["assets/track2.flac"] == b"flac"
    bars = render._track_bars(manifest)
    assert bars["assets/track2.flac"] == [0.5, 2.5, 4.5]
    manifest["more_tracks"][0]["downbeat_confidence"] = 0.1
    assert render._track_bars(manifest)["assets/track2.flac"] == [0.5, 1.0, 1.5]
