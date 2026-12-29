"""`jbrain.video.master`: the page's master out as the audio data its reactions read.

The bug it exists for (owner, 2026-12-29): two songs back to back, and the spectrum read the
first song's analysis alone, so from the second song on it froze on the first one's last frame.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import shutil
import tempfile
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from jbrain.video import audio_data, master
from jbrain.video.audio_data import AUDIO_DATA_PATH, RATE
from jbrain.video.master import Play, grid, is_plain, lyrics_in, mixdown, plays, read_lyrics
from jbrain.video.render import build_project

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


class Blobs:
    """A BlobStore in memory whose `path_for` holds the same bytes, for ffmpeg to read."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self._dir = tempfile.TemporaryDirectory()

    async def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.data[sha] = data
        self.path_for(sha).write_bytes(data)
        return sha

    async def put_stream(self, chunks: AsyncIterator[bytes]) -> str:
        return await self.put(b"".join([c async for c in chunks]))

    async def get(self, sha256: str) -> bytes:
        if sha256 not in self.data:
            raise FileNotFoundError(sha256)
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


def _page(audio: str, seconds: float = 6.0) -> str:
    return (
        "<!doctype html><html><head><script src='vendor/gsap.min.js'></script></head><body>"
        f'<div id="root" data-composition-id="main" data-start="0" data-duration="{seconds:g}"'
        f' data-width="320" data-height="180">{audio}</div></body></html>'
    )


def _tag(src: str, start: float, duration: float, **extra: str) -> str:
    more = "".join(f' {k.replace("_", "-")}="{v}"' for k, v in extra.items())
    return (
        f'<audio src="assets/{src}" data-start="{start:g}" data-duration="{duration:g}"'
        f' data-volume="1"{more}></audio>'
    )


def _wav(seconds: float, freq: float, *, clicks_bpm: float = 0.0) -> bytes:
    t = np.arange(round(seconds * RATE)) / RATE
    x = 0.3 * np.sin(2 * np.pi * freq * t)
    if clicks_bpm:
        x += 0.6 * (np.mod(t, 60 / clicks_bpm) < 0.02)
    pcm = (np.clip(x, -1, 1) * 32000).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def _play(src: str, start: float, length: float | None, **kw: Any) -> Play:
    base: dict[str, Any] = {
        "media_start": 0.0,
        "rate": 1.0,
        "volume": 1.0,
        "lane": (),
        "fade_in": 0.0,
        "fade_out": 0.0,
    }
    return Play(src=src, start=start, length=length, **(base | kw))


# ---- reading the page --------------------------------------------------------------------------


def test_plays_reads_each_audio_element_as_the_renderer_plays_it() -> None:
    points = [{"t": 0, "v": 0.5}]
    lane = json.dumps({"version": 1, "lanes": [{"target": "volume", "points": points}]})
    quoted = lane.replace('"', "&quot;")
    page = _page(
        _tag("track.mp3", 0, 3)
        + _tag("track2.mp3", 2.5, 3, data_media_start="1.5", data_automation=quoted)
        + '<audio src="assets/mute.mp3" data-start="0" data-volume="0"></audio>'
    )
    first, second = plays(page)
    assert (first.src, first.start, first.length) == ("assets/track.mp3", 0.0, 3.0)
    assert (second.start, second.media_start, second.lane) == (2.5, 1.5, ((0.0, 0.5),))


def test_one_play_of_the_soundtrack_from_the_top_keeps_its_own_analysis() -> None:
    one = [_play("assets/track.mp3", 0.0, 200.0)]
    assert is_plain(one, "assets/track.mp3")
    assert not is_plain([*one, _play("assets/track2.mp3", 200.0, 100.0)], "assets/track.mp3")
    assert not is_plain([_play("assets/track.mp3", 4.0, 200.0)], "assets/track.mp3")
    assert not is_plain([_play("assets/track.mp3", 0.0, 9.0, media_start=30.0)], "assets/track.mp3")


# ---- the mixdown -------------------------------------------------------------------------------


def test_the_mixdown_lays_each_play_where_it_plays_at_its_gain() -> None:
    a = np.ones(RATE, dtype=np.float32)
    b = np.arange(2 * RATE, dtype=np.float32) / (2 * RATE)
    out = mixdown(
        [
            _play("a", 0.0, 1.0, volume=0.5),
            _play("b", 1.0, None, media_start=1.0, lane=((0.0, 2.0), (1.0, 2.0))),
        ],
        {"a": a, "b": b},
        3.0,
    )
    assert len(out) == 3 * RATE
    assert out[RATE // 2] == pytest.approx(0.5)
    # `b` from its own second 1, doubled by its lane, and silent once its file runs out.
    assert out[RATE + 10] == pytest.approx(2 * (RATE + 10) / (2 * RATE), rel=1e-4)
    assert out[2 * RATE + 10] == 0.0


def test_fades_and_rates_shape_a_play() -> None:
    x = np.ones(4 * RATE, dtype=np.float32)
    faded = mixdown([_play("x", 0.0, 2.0, fade_in=1.0, fade_out=1.0)], {"x": x}, 2.0)
    assert faded[0] == 0.0 and faded[RATE] == pytest.approx(1.0, abs=1e-3)
    fast = mixdown([_play("x", 0.0, None, rate=2.0)], {"x": x}, 4.0)
    assert fast[RATE] == 1.0 and fast[3 * RATE] == 0.0  # 4 s of file in 2 s


# ---- beats, bars and sung lines ----------------------------------------------------------------


def test_the_grid_follows_each_song_and_hands_over_inside_a_crossfade() -> None:
    songs = {
        "a": {"beats": [0.5, 1.5, 2.5, 3.5], "downbeats": [0.5], "downbeat_confidence": 0.9},
        "b": {"beats": [0.2, 1.2, 2.2, 3.2], "downbeats": [0.2, 2.2], "downbeat_confidence": 0.6},
    }
    plays_ = [_play("a", 0.0, 4.0), _play("b", 3.0, 4.0)]  # a 1 s crossfade, 3-4 s
    owned = master._owned(plays_, {"a": 4.0, "b": 4.0})
    assert [(lo, hi) for _, lo, hi in owned] == [(0.0, 3.5), (3.5, 7.0)]
    beats, bars, sure = grid(owned, songs)
    assert beats == [0.5, 1.5, 2.5, 4.2, 5.2, 6.2]
    assert bars == [0.5, 5.2]
    assert sure == 0.6


def test_a_repeated_song_carries_its_grid_and_lyrics_into_each_play() -> None:
    song = {"beats": [1.0, 2.0], "downbeats": [1.0]}
    plays_ = [_play("a", 0.0, 3.0), _play("a", 3.0, 3.0)]
    owned = master._owned(plays_, {"a": 3.0})
    beats, _, _ = grid(owned, {"a": song})
    assert beats == [1.0, 2.0, 4.0, 5.0]
    sung = {"a": [{"text": "hi", "start": 1.0, "end": 1.5, "section": "Verse 1"}]}
    assert [(ln["start"], ln["end"]) for ln in lyrics_in(owned, sung)] == [(1.0, 1.5), (4.0, 4.5)]


def test_the_sung_lines_are_read_back_from_a_songs_audio_data() -> None:
    x = np.zeros(RATE, dtype=np.float32)
    lines = [{"text": "la", "start": 0.1, "end": 0.4, "section": "Chorus"}]
    js = audio_data.to_js(audio_data.analyze_samples(x), lines)
    assert read_lyrics(js) == lines
    assert read_lyrics(b"window.__audio={};\n") == []
    assert read_lyrics(b"not audio data") == []
    assert read_lyrics(b"window.__audio={broken;") == []


# ---- the whole master --------------------------------------------------------------------------


def _bands(js: bytes) -> tuple[np.ndarray, dict[str, Any]]:
    data = json.loads(js[len(b"window.__audio=") :].rstrip().rstrip(b";"))
    raw = np.frombuffer(base64.b64decode(data["bands"]), dtype=np.uint8)
    return raw.reshape(-1, len(data["bandHz"]) - 1).astype(float), data


async def _manifest(blobs: Blobs, songs: list[bytes], lyrics: bool = False) -> dict[str, Any]:
    entries = []
    for i, wav in enumerate(songs):
        sung = [{"text": f"line {i}", "start": 0.5, "end": 1.0, "section": "Verse"}]
        analysis = audio_data.analyze(wav)
        entry: dict[str, Any] = {
            "name": "track.wav" if i == 0 else f"track{i + 1}.wav",
            "sha256": await blobs.put(wav),
            "media_type": "audio/wav",
            **analysis.track_fields(),
            "audio_data_sha256": await blobs.put(
                audio_data.to_js(analysis, sung if lyrics else None)
            ),
        }
        if lyrics:
            entry["lyric_lines"] = 1
        entries.append(entry)
    return {"track": entries[0], "more_tracks": entries[1:]}


@needs_ffmpeg
async def test_the_second_song_moves_the_bars_where_the_first_songs_data_froze() -> None:
    blobs = Blobs()
    # A low tone, then a high one: the master's loudest band moves when the second song starts.
    manifest = await _manifest(blobs, [_wav(3, 100, clicks_bpm=120), _wav(3, 3000)], lyrics=True)
    page = _page(_tag("track.wav", 0, 3) + _tag("track2.wav", 3, 3, data_crossfade="off"))
    files = {
        "assets/track.wav": blobs.data[manifest["track"]["sha256"]],
        "assets/track2.wav": blobs.data[manifest["more_tracks"][0]["sha256"]],
    }
    js = await master.master_data(page, manifest, files, blobs)
    assert js is not None
    bands, data = _bands(js)
    assert data["duration"] == pytest.approx(6.0, abs=0.05)
    early, late = bands[30:80].mean(axis=0), bands[110:170].mean(axis=0)
    assert int(np.argmax(early)) < int(np.argmax(late))
    assert late.max() > 100  # the second song is heard, not a frozen last frame
    assert [ln["text"] for ln in data["lyrics"]] == ["line 0", "line 1"]
    assert data["lyrics"][1]["start"] == pytest.approx(3.5)
    # A second build of the same project is the cached master.
    assert await master.master_data(page, manifest, files, blobs) is js


@needs_ffmpeg
async def test_the_soundtrack_played_once_keeps_its_stored_data() -> None:
    blobs = Blobs()
    manifest = await _manifest(blobs, [_wav(2, 200)])
    page = _page(_tag("track.wav", 0, 2), seconds=2)
    files = {"assets/track.wav": blobs.data[manifest["track"]["sha256"]]}
    assert await master.master_data(page, manifest, files, blobs) is None
    assert await master.master_data(page, None, files, blobs) is None


async def test_audio_the_box_cannot_decode_keeps_the_stored_data() -> None:
    blobs = Blobs()
    manifest = {"track": {"name": "track.mp3", "sha256": "x"}}
    page = _page(_tag("track.mp3", 0, 3) + _tag("track.mp3", 3, 3))
    files = {"assets/track.mp3": b"not audio at all"}
    assert await master.master_data(page, manifest, files, blobs) is None


@needs_ffmpeg
async def test_a_project_that_plays_two_songs_ships_the_master() -> None:
    blobs = Blobs()
    manifest = await _manifest(blobs, [_wav(3, 150), _wav(3, 2500)])
    stored = blobs.data[manifest["track"]["audio_data_sha256"]]
    page = _page(_tag("track.wav", 0, 3) + _tag("track2.wav", 3, 3))
    files = await build_project(page, manifest, blobs, jb_audio=b"", jb_fx=b"")
    assert files[AUDIO_DATA_PATH] != stored
    _, data = _bands(files[AUDIO_DATA_PATH])
    assert data["duration"] == pytest.approx(6.0, abs=0.05)
    assert math.isfinite(data["bpm"])


def test_a_play_cut_by_the_page_still_fades_where_its_element_ends() -> None:
    x = np.ones(4 * RATE, dtype=np.float32)
    out = mixdown([_play("x", 0.0, 4.0, fade_out=1.0)], {"x": x}, 2.0)
    assert out[-1] == pytest.approx(1.0)  # the fade is at 3-4 s, past the page's end


def test_a_play_inside_the_one_before_it_speaks_for_nothing() -> None:
    plays_ = [_play("a", 0.0, 10.0), _play("a", 2.0, 3.0), _play("a", 9.0, 5.0)]
    owned = master._owned(plays_, {"a": 20.0})
    assert [(lo, hi) for _, lo, hi in owned] == [(0.0, 9.5), (9.5, 14.0)]


async def test_a_page_that_plays_none_of_the_songs_keeps_the_stored_data() -> None:
    manifest = {"track": {"name": "track.mp3", "sha256": "x"}}
    page = _page(_tag("n1.wav", 0, 3) + _tag("n2.wav", 3, 3))
    files = {"assets/n1.wav": b"a", "assets/n2.wav": b"b"}
    assert await master.master_data(page, manifest, files, Blobs()) is None
