"""Stems (YUE2_MUSIC_PLAN §6b, Y5): the mix that takes an instrument out of the exact take, the
sidecar client, the stored split and mix, the song page's routes and jerv's `edit_music remove`.
The sidecar is an httpx mock and the "song" is two synthetic tones, one per stem, so a mix can
be checked by which tone is left."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import httpx
import numpy as np
import pytest
import soundfile as sf
from fastapi import HTTPException

from jbrain.agent.musicmaketools import build_music_make_handlers
from jbrain.api import music_render
from jbrain.models.music import GeneratedMusic
from jbrain.music import edit_plan, stems
from tests.unit.test_make_loop_tool import SOURCE, _ctx, _Repo, _track

RATE = 22050
DRUM_HZ, BASS_HZ = 1000.0, 300.0
OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


def _tone(hz: float, seconds: float = 4.0, level: float = 0.3) -> np.ndarray:
    t = np.arange(round(seconds * RATE)) / RATE
    x = (level * np.sin(2 * np.pi * hz * t)).astype(np.float32)
    return np.stack([x, x], 1)


def _flac(audio: np.ndarray) -> bytes:
    out = io.BytesIO()
    sf.write(out, audio, RATE, format="FLAC", subtype="PCM_24")
    return out.getvalue()


def _wav(audio: np.ndarray) -> bytes:
    out = io.BytesIO()
    sf.write(out, audio, RATE, format="WAV", subtype="FLOAT")
    return out.getvalue()


def _split_of(audio: np.ndarray) -> dict[str, np.ndarray]:
    """What a perfect splitter would return for the drums-plus-bass song."""
    silent = np.zeros_like(audio)
    return {"vocals": silent, "drums": _tone(DRUM_HZ), "bass": _tone(BASS_HZ), "other": silent}


SONG = _tone(DRUM_HZ) + _tone(BASS_HZ)


def _zip(parts: dict[str, np.ndarray]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, audio in parts.items():
            archive.writestr(f"{name}.flac", _flac(audio))
    return buf.getvalue()


def _level_at(mp3: bytes, hz: float) -> float:
    audio, rate = sf.read(io.BytesIO(mp3), dtype="float32", always_2d=True)
    spectrum = np.abs(np.fft.rfft(audio[:, 0]))
    freqs = np.fft.rfftfreq(len(audio), 1 / rate)
    return float(spectrum[np.argmin(np.abs(freqs - hz))])


# --- the gains, the mix and its words ---------------------------------------------------------


def test_remove_and_keep_become_four_gains() -> None:
    assert stems.gains_for(remove=["drums"]) == {
        "vocals": 1.0,
        "drums": 0.0,
        "bass": 1.0,
        "other": 1.0,
    }
    assert stems.gains_for(keep=["Vocals"]) == {
        "vocals": 1.0,
        "drums": 0.0,
        "bass": 0.0,
        "other": 0.0,
    }


@pytest.mark.parametrize(
    ("kw", "words"),
    [
        ({}, "not both or neither"),
        ({"remove": ["drums"], "keep": ["bass"]}, "not both or neither"),
        ({"remove": ["kazoo"]}, "No stem 'kazoo'"),
        ({"remove": list(stems.STEMS)}, "silence"),
    ],
)
def test_an_unusable_remove_is_refused(kw: dict, words: str) -> None:
    with pytest.raises(stems.StemsError, match=words):
        stems.gains_for(**kw)


@pytest.mark.parametrize(
    ("gains", "words"),
    [
        ({"kazoo": 0.0}, "No stem"),
        ({"drums": 2.0}, "from 0 to 1.5"),
        ({"drums": -0.1}, "from 0 to 1.5"),
        ({}, "the song as it is"),
        ({s: 0.0 for s in stems.STEMS}, "silence"),
    ],
)
def test_a_mixer_setting_out_of_range_is_refused(gains: dict, words: str) -> None:
    with pytest.raises(stems.StemsError, match=words):
        stems.check_gains(gains)


@pytest.mark.parametrize(
    ("gains", "label"),
    [
        ({"vocals": 0.0}, "karaoke"),
        ({"drums": 0.0, "bass": 0.0, "other": 0.0}, "vocals only"),
        ({"drums": 0.0, "bass": 0.7}, "no drums, bass 70%"),
    ],
)
def test_a_mix_is_named_as_the_page_shows_it(gains: dict, label: str) -> None:
    assert stems.mix_label(stems.check_gains(gains)) == label


def test_removing_the_drums_takes_out_only_the_drums() -> None:
    parts = {k: _flac(v) for k, v in _split_of(SONG).items()}
    mp3, seconds = stems.mix(_wav(SONG), parts, stems.gains_for(remove=["drums"]))
    assert seconds == pytest.approx(4.0, abs=0.1)
    whole = _wav(SONG)
    as_mp3 = io.BytesIO()
    audio, _ = sf.read(io.BytesIO(whole), dtype="float32", always_2d=True)
    sf.write(as_mp3, audio, RATE, format="MP3")
    before = as_mp3.getvalue()
    assert _level_at(mp3, DRUM_HZ) < 0.02 * _level_at(before, DRUM_HZ)
    assert _level_at(mp3, BASS_HZ) == pytest.approx(_level_at(before, BASS_HZ), rel=0.1)


def test_what_the_stems_missed_stays_in_the_take() -> None:
    """A mix subtracts what is turned down, so a part no stem caught is kept, not dropped."""
    missed = _tone(2000.0, level=0.1)
    parts = {k: _flac(v) for k, v in _split_of(SONG).items()}
    mp3, _ = stems.mix(_wav(SONG + missed), parts, stems.gains_for(remove=["drums"]))
    assert _level_at(mp3, 2000.0) > 0.5 * _level_at(mp3, BASS_HZ) / 3


def test_stems_of_another_rate_are_refused() -> None:
    other = io.BytesIO()
    sf.write(other, _tone(DRUM_HZ), 16000, format="FLAC")
    with pytest.raises(stems.StemsError, match="split the song again"):
        stems.mix(_wav(SONG), {"drums": other.getvalue()}, {"drums": 0.0})


def test_the_split_round_trips_and_a_short_stem_is_caught() -> None:
    flac, frames = stems.to_flac(_wav(SONG))
    assert flac[:4] == b"fLaC" and frames == len(SONG)
    got = stems.unpack(_zip(_split_of(SONG)), flac, frames)
    assert set(got) == set(stems.STEMS)
    short = _split_of(SONG) | {"bass": _tone(BASS_HZ, seconds=3.0)}
    with pytest.raises(stems.StemsUnavailable, match="bass stem doesn't match"):
        stems.unpack(_zip(short), flac, frames)
    with pytest.raises(stems.StemsUnavailable, match="unreadable"):
        stems.unpack(b"not a zip", flac, frames)


def test_a_zip_that_would_balloon_the_api_is_never_read() -> None:
    """A compressed member could expand past anything four stems weigh; it is refused by its
    header, as is a member far larger than the take."""
    flac, frames = stems.to_flac(_wav(SONG))
    deflated = io.BytesIO()
    with zipfile.ZipFile(deflated, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, audio in _split_of(SONG).items():
            archive.writestr(f"{name}.flac", _flac(audio))
    with pytest.raises(stems.StemsUnavailable, match="unreadable"):
        stems.unpack(deflated.getvalue(), flac, frames)
    big = io.BytesIO()
    with zipfile.ZipFile(big, "w") as archive:
        for name in stems.STEMS:
            archive.writestr(f"{name}.flac", b"\0" * (stems.stem_bytes_max(frames, 2) + 1))
    with pytest.raises(stems.StemsUnavailable, match="unreadable"):
        stems.unpack(big.getvalue(), flac, frames)
    garbage = io.BytesIO()
    with zipfile.ZipFile(garbage, "w") as archive:
        for name in stems.STEMS:
            archive.writestr(f"{name}.flac", b"not audio")
    with pytest.raises(stems.StemsUnavailable, match="unreadable"):
        stems.unpack(garbage.getvalue(), flac, frames)


def test_only_a_digest_is_taken_from_the_column() -> None:
    sha = "a" * 64
    assert stems.stem_sha({"drums": {"mp3": sha}}, "drums", "mp3") == sha
    assert stems.stem_sha({"drums": {"mp3": "../../etc/passwd"}}, "drums", "mp3") is None
    assert stems.stem_sha(None, "drums", "mp3") is None


def test_undecodable_audio_is_a_stems_error() -> None:
    with pytest.raises(stems.StemsError):
        stems.to_flac(b"nope")
    with pytest.raises(stems.StemsError):
        stems.mix(b"nope", {}, {"drums": 0.0})


def test_a_preview_is_an_mp3() -> None:
    mp3 = stems.preview(_flac(_tone(DRUM_HZ)))
    assert sf.info(io.BytesIO(mp3)).format == "MP3"


# --- the sidecar client -----------------------------------------------------------------------


def _client(handler: Any, base: str = "http://stems:8000") -> stems.StemsClient:
    return stems.StemsClient(base, transport=httpx.MockTransport(handler))


async def test_the_client_posts_the_take_and_relays_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stems, "_POLL_S", 0.0)
    seen: list[float] = []
    posted: list[bytes] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/progress":
            return httpx.Response(200, json={"busy": True, "done": 0.5})
        posted.append(request.content)
        await asyncio.sleep(0.05)
        return httpx.Response(200, content=b"zip")

    out = await _client(handler).separate(b"flac", seen.append)
    assert out == b"zip" and posted == [b"flac"] and 0.5 in seen


@pytest.mark.parametrize(
    ("response", "error", "words"),
    [
        (httpx.Response(400, text="the audio is empty"), stems.StemsError, "the audio is empty"),
        (httpx.Response(500), stems.StemsUnavailable, "failed on that song"),
    ],
)
async def test_the_client_says_why_a_split_failed(
    response: httpx.Response, error: type[Exception], words: str
) -> None:
    with pytest.raises(error, match=words):
        await _client(lambda _r: response).separate(b"flac")


async def test_a_body_past_four_stems_worth_is_cut_off() -> None:
    with pytest.raises(stems.StemsUnavailable, match="more than four stems"):
        await _client(lambda _r: httpx.Response(200, content=b"x" * 200)).separate(
            b"flac", max_bytes=100
        )


async def test_an_unreachable_or_unset_sidecar_is_unavailable() -> None:
    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(stems.StemsUnavailable, match="isn't answering"):
        await _client(down).separate(b"flac")
    unset = stems.StemsClient("")
    assert not unset.configured
    with pytest.raises(stems.StemsUnavailable, match="aren't set up"):
        await unset.separate(b"flac")


# --- the stored split and mix ----------------------------------------------------------------


class _Blobs:
    def __init__(self, store: dict[str, bytes]) -> None:
        self.store = store

    async def get(self, sha: str) -> bytes:
        if sha not in self.store:
            raise FileNotFoundError(sha)
        return self.store[sha]

    async def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.store[sha] = data
        return sha

    async def exists(self, sha: str) -> bool:
        return sha in self.store

    def path_for(self, sha: str) -> str:
        return f"/blobs/{sha}"


class _StemRepo(_Repo):
    async def insert(self, session: object, **kw: Any) -> GeneratedMusic:
        row = await super().insert(session, **kw)
        row.created_at = datetime(2026, 12, 18, tzinfo=UTC)
        return row

    async def set_stems(self, session: object, music_id: str, found: dict) -> GeneratedMusic | None:
        row = self.rows.get(music_id)
        if row is not None:
            row.stems = found
        return row


class _Splitter:
    """The sidecar as the client sees it: splits whatever it is sent perfectly."""

    configured = True

    def __init__(self) -> None:
        self.calls = 0

    async def separate(self, flac: bytes, on_split: Any = None, **_kw: Any) -> bytes:
        self.calls += 1
        if on_split is not None:
            on_split(1.0)
        audio, _ = sf.read(io.BytesIO(flac), dtype="float32", always_2d=True)
        return _zip(_split_of(audio))


@pytest.fixture
def scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    for where in ("jbrain.music.stems", "jbrain.agent.musicmaketools", "jbrain.api.music_render"):
        monkeypatch.setattr(f"{where}.scoped_session", _s)


def _song(**over: Any) -> GeneratedMusic:
    fields = {"title": "Stay", "lyrics": "[Verse]\nhello", "starred": False, "tags": []}
    row = _track(**{**fields, "in_library": True, **over})
    row.created_at = datetime(2026, 12, 18, tzinfo=UTC)
    return row


async def _split(repo: _StemRepo, blobs: _Blobs, splitter: _Splitter) -> GeneratedMusic:
    return await stems.split_track(
        repo.rows[str(SOURCE)],
        ctx=cast(Any, None),
        client=cast(Any, splitter),
        blob_store=cast(Any, blobs),
        repo=cast(Any, repo),
        maker=cast(Any, None),
    )


@pytest.mark.usefixtures("scoped")
async def test_a_track_is_split_once_and_keeps_each_stem_twice() -> None:
    repo, blobs, splitter = (
        _StemRepo({str(SOURCE): _song()}),
        _Blobs({"sha-src": _wav(SONG)}),
        _Splitter(),
    )
    row = await _split(repo, blobs, splitter)
    assert row.stems is not None and set(row.stems) == set(stems.STEMS)
    assert all(blobs.store[row.stems[s]["flac"]][:4] == b"fLaC" for s in stems.STEMS)
    assert all(
        sf.info(io.BytesIO(blobs.store[row.stems[s]["mp3"]])).format == "MP3" for s in stems.STEMS
    )
    await _split(repo, blobs, splitter)
    assert splitter.calls == 1


@pytest.mark.usefixtures("scoped")
@pytest.mark.parametrize(
    ("row", "store", "words"),
    [
        (_song(loop_bars=8), {"sha-src": b""}, "A loop can't be split"),
        (_song(), {}, "audio is missing"),
    ],
)
async def test_a_split_that_can_t_run_says_why(
    row: GeneratedMusic, store: dict, words: str
) -> None:
    with pytest.raises(stems.StemsError, match=words):
        await _split(_StemRepo({str(SOURCE): row}), _Blobs(store), _Splitter())


@pytest.mark.usefixtures("scoped")
async def test_a_mix_is_a_new_version_of_the_same_take() -> None:
    repo, blobs = _StemRepo({str(SOURCE): _song()}), _Blobs({"sha-src": _wav(SONG)})
    split = await _split(repo, blobs, _Splitter())
    row = await stems.store_mix(
        split,
        {"vocals": 0.0},
        ctx=cast(Any, None),
        blob_store=cast(Any, blobs),
        repo=cast(Any, repo),
        maker=cast(Any, None),
    )
    kw = repo.inserted or {}
    assert (kw["source_id"], kw["title"], kw["lyrics"], kw["seed"]) == (
        SOURCE,
        "Stay (karaoke)",
        "",
        split.seed,
    )
    assert row.media_type == "audio/mpeg" and kw["render_seconds"] == 0.0


@pytest.mark.usefixtures("scoped")
async def test_a_mix_needs_stems_and_an_untitled_song_is_named_by_its_mix() -> None:
    repo, blobs = _StemRepo({str(SOURCE): _song(title="")}), _Blobs({"sha-src": _wav(SONG)})
    kw = dict(ctx=None, blob_store=blobs, repo=repo, maker=None)
    with pytest.raises(stems.StemsError, match="Split the song"):
        await stems.store_mix(repo.rows[str(SOURCE)], {"drums": 0.0}, **cast(Any, kw))
    split = await _split(repo, blobs, _Splitter())
    await stems.store_mix(split, {"drums": 0.0}, **cast(Any, kw))
    assert (repo.inserted or {})["title"] == "No drums"
    split.stems = {s: {"flac": "f" * 64, "mp3": "f" * 64} for s in stems.STEMS}
    with pytest.raises(stems.StemsError, match="stems are missing"):
        await stems.store_mix(split, {"drums": 0.0}, **cast(Any, kw))


# --- the song page's routes ------------------------------------------------------------------


def _request(repo: _StemRepo, blobs: _Blobs, client: Any = None) -> Any:
    state = SimpleNamespace(
        generated_music_repo=repo,
        blob_store=blobs,
        session_maker=object(),
        stems=client if client is not None else _Splitter(),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state), headers={})


async def _settled(request: Any, job_id: str) -> music_render.StemJobOut:
    for _ in range(200):
        out = await music_render.get_stem_job(job_id, OWNER, request)
        if out.state != "running":
            return out
        await asyncio.sleep(0.01)
    raise AssertionError("the split never ended")


@pytest.mark.usefixtures("scoped")
async def test_the_page_splits_plays_and_mixes_a_song() -> None:
    repo, blobs = _StemRepo({str(SOURCE): _song()}), _Blobs({"sha-src": _wav(SONG)})
    request = _request(repo, blobs)
    started = await music_render.split_music_stems(str(SOURCE), OWNER, request)
    again = await music_render.split_music_stems(str(SOURCE), OWNER, request)
    assert again.id == started.id
    done = await _settled(request, started.id)
    assert done.state == "done" and done.track is not None and done.track.stems is True
    assert done.done == 100
    served = await music_render.serve_music_stem(str(SOURCE), "drums", OWNER, request)
    assert served.media_type == "audio/mpeg"
    mixed = await music_render.mix_music_stems(
        str(SOURCE), music_render.MixRequest(gains={"drums": 0.0, "bass": 0.7}), OWNER, request
    )
    assert mixed.title == "Stay (no drums, bass 70%)" and mixed.stems is False


@pytest.mark.usefixtures("scoped")
async def test_the_routes_refuse_cleanly() -> None:
    repo, blobs = _StemRepo({str(SOURCE): _song()}), _Blobs({"sha-src": _wav(SONG)})
    request = _request(repo, blobs)
    for stem, words in (("kazoo", "no such stem"), ("drums", "isn't split")):
        with pytest.raises(HTTPException, match=words):
            await music_render.serve_music_stem(str(SOURCE), stem, OWNER, request)
    with pytest.raises(HTTPException) as exc:
        await music_render.mix_music_stems(
            str(SOURCE), music_render.MixRequest(gains={"drums": 0.0}), OWNER, request
        )
    assert exc.value.status_code == 400 and "Split the song" in str(exc.value.detail)
    with pytest.raises(HTTPException) as exc:
        await music_render.split_music_stems(str(uuid.uuid4()), OWNER, request)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await music_render.split_music_stems(
            str(SOURCE), OWNER, _request(repo, blobs, stems.StemsClient(""))
        )
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException) as exc:
        await music_render.get_stem_job("nope", OWNER, request)
    assert exc.value.status_code == 404


@pytest.mark.usefixtures("scoped")
async def test_a_failed_split_reports_its_words() -> None:
    class _Down(_Splitter):
        async def separate(self, flac: bytes, on_split: Any = None, **_kw: Any) -> bytes:
            raise stems.StemsUnavailable("The stems service isn't answering; try again shortly.")

    request = _request(_StemRepo({str(SOURCE): _song()}), _Blobs({"sha-src": _wav(SONG)}), _Down())
    started = await music_render.split_music_stems(str(SOURCE), OWNER, request)
    done = await _settled(request, started.id)
    assert (done.state, done.error_status) == ("failed", 503)
    assert done.error is not None and "isn't answering" in done.error
    assert music_render.classify_stems(stems.StemsError("x")) == (400, "x")


# --- jerv's edit_music remove ----------------------------------------------------------------


class _PrefixRepo(_StemRepo):
    async def get_by_prefix(self, session: object, prefix: str) -> GeneratedMusic | None:
        return next((r for k, r in self.rows.items() if k.startswith(prefix)), None)

    async def find_by_title(self, session: object, title: str) -> list[GeneratedMusic]:
        words = title.strip().lower()
        exact = [r for r in self.rows.values() if r.title.lower() == words]
        return exact or [r for r in self.rows.values() if words in r.title.lower()]


def _edit(repo: _StemRepo, blobs: _Blobs, client: Any) -> Any:
    handlers = build_music_make_handlers(
        *cast(Any, (object(), blobs, repo, object())), stems_client=client
    )
    return handlers


@pytest.mark.usefixtures("yue2_probe_only")
def test_edit_music_is_offered_for_stems_before_yue2_is() -> None:
    repo, blobs = _PrefixRepo({}), _Blobs({})
    handlers = _edit(repo, blobs, _Splitter())
    assert "edit_music" in handlers and "track_score" not in handlers
    assert "edit_music" not in _edit(repo, blobs, stems.StemsClient(""))


@pytest.mark.usefixtures("scoped")
async def test_remove_the_drums_from_chat_keeps_the_take() -> None:
    repo, blobs = _PrefixRepo({str(SOURCE): _song()}), _Blobs({"sha-src": _wav(SONG)})
    seen: list[tuple] = []
    edit = _edit(repo, blobs, _Splitter())["edit_music"]
    out = await edit(
        {"music_id": str(SOURCE)[:8], "remove": "drums"},
        _ctx(emit_progress=lambda *a: seen.append(a)),
    )
    assert "Mix made and shown" in out and "no drums" in out
    assert (repo.inserted or {})["source_id"] == SOURCE
    assert (repo.inserted or {})["in_library"] is False
    assert any("Splitting the song" in str(step[-1]) for step in seen)
    assert out.view is not None and out.view.data["music_id"] != str(SOURCE)


@pytest.mark.usefixtures("scoped")
async def test_a_song_made_on_the_music_screen_is_found_by_its_name() -> None:
    """Owner, 2026-12-19: "from agent chat I need to be able to tell it to remove drums" of a
    song no result in the chat ever gave an id for."""
    repo = _PrefixRepo({str(SOURCE): _song(title="Saturday Morning")})
    blobs = _Blobs({"sha-src": _wav(SONG)})
    out = await _edit(repo, blobs, _Splitter())["edit_music"](
        {"music_id": "saturday morning", "remove": ["drums"]}, _ctx()
    )
    assert "Mix made and shown" in out
    assert (repo.inserted or {})["source_id"] == SOURCE


@pytest.mark.usefixtures("scoped")
async def test_the_owners_filed_song_wins_over_a_newer_chat_track_of_its_name() -> None:
    """A builder can title its track anything: the owner's name means the owner's song."""
    newer = uuid.UUID("33333333-3333-4333-8333-333333333333")
    track = _song(id=newer, title="Saturday Morning", in_library=False)
    track.created_at = datetime(2026, 12, 20, tzinfo=UTC)
    # The newer chat track is listed first, as find_by_title orders them.
    repo = _PrefixRepo({str(newer): track, str(SOURCE): _song(title="Saturday Morning")})
    blobs = _Blobs({"sha-src": _wav(SONG)})
    out = await _edit(repo, blobs, _Splitter())["edit_music"](
        {"music_id": "Saturday Morning", "remove": ["drums"]}, _ctx()
    )
    assert "Mix made and shown" in out
    assert (repo.inserted or {})["source_id"] == SOURCE


@pytest.mark.usefixtures("scoped")
async def test_a_builder_remixes_a_crew_track_by_id_and_never_by_name() -> None:
    """BUILDER_AGENTS_PLAN B4b: a builder's edit_music finds a track only within its crew's
    reach, by id; a name would reach the owner's library. Its mix is its crew's."""
    from tests.unit.test_make_loop_tool import _builder

    class _Crew(_PrefixRepo):
        async def get_in_crew(
            self, session: object, ref: str, *, chat: uuid.UUID, granted: frozenset[uuid.UUID]
        ) -> GeneratedMusic | None:
            hit = next((r for k, r in self.rows.items() if k.startswith(ref)), None)
            return hit if hit is not None and hit.id in granted else None

    repo = _Crew({str(SOURCE): _song(title="Saturday Morning")})
    edit = _edit(repo, _Blobs({"sha-src": _wav(SONG)}), _Splitter())["edit_music"]
    by_name = await edit({"music_id": "Saturday Morning", "remove": ["drums"]}, _builder())
    assert "No track with that id is yours to use" in by_name
    not_handed = await edit({"music_id": str(SOURCE), "remove": ["drums"]}, _builder())
    assert "No track with that id is yours to use" in not_handed and repo.inserted is None
    handed = _builder({f"music:{SOURCE}"})
    # The shelf's key names it as well as the bare id.
    out = await edit({"music_id": f"music:{str(SOURCE)[:8]}", "remove": ["drums"]}, handed)
    assert "Mix made and shown" in out
    assert (repo.inserted or {})["agent_session_id"] == "child-1"
    assert handed.tree is not None and handed.tree.crew_renders == 1
    # Its stems are split now: another mix is CPU work, outside the render queue and caps.
    again = await edit({"music_id": str(SOURCE), "levels": {"drums": 50}}, handed)
    assert "Mix made and shown" in again and handed.tree.crew_renders == 1


@pytest.mark.usefixtures("scoped")
async def test_a_name_that_fits_several_songs_or_none_says_so() -> None:
    other = uuid.UUID("22222222-2222-4222-8222-222222222222")
    repo = _PrefixRepo(
        {
            str(SOURCE): _song(title="Saturday Morning"),
            str(other): _song(id=other, title="Saturday Night"),
        }
    )
    edit = _edit(repo, _Blobs({}), _Splitter())["edit_music"]
    several = await edit({"music_id": "saturday", "remove": ["drums"]}, _ctx())
    assert "Several songs match" in several and str(other)[:8] in several
    none = await edit({"music_id": "Sunday", "remove": ["drums"]}, _ctx())
    assert "No track Sunday" in none and "song's name" in none


@pytest.mark.usefixtures("yue2_probe_only")
@pytest.mark.usefixtures("scoped")
@pytest.mark.parametrize(
    ("args", "words"),
    [
        ({"remove": ["drums"], "style": "x"}, "without `style`"),
        ({"remove": ["drums"], "key": "+2", "longer": 8}, "without `key`, `longer`"),
        ({"remove": ["kazoo"]}, "No stem 'kazoo'"),
        ({"style": "x"}, "YuE2 isn't offered"),
        ({"keep": list(stems.STEMS)}, "the song as it is"),
    ],
)
async def test_what_a_stems_edit_cant_take_is_refused(args: dict, words: str) -> None:
    repo, blobs = _PrefixRepo({str(SOURCE): _song()}), _Blobs({"sha-src": _wav(SONG)})
    out = await _edit(repo, blobs, _Splitter())["edit_music"](
        {"music_id": str(SOURCE), **args}, _ctx()
    )
    assert words in out


@pytest.mark.usefixtures("scoped")
async def test_a_split_that_fails_in_chat_is_a_sentence() -> None:
    repo, blobs = _PrefixRepo({str(SOURCE): _song(loop_bars=8)}), _Blobs({"sha-src": b""})
    out = await _edit(repo, blobs, _Splitter())["edit_music"](
        {"music_id": str(SOURCE), "keep": ["vocals"]}, _ctx()
    )
    assert "A loop can't be split" in out


# --- the ask bar ------------------------------------------------------------------------------


def test_the_ask_bar_plans_a_stems_edit_alone() -> None:
    plan = edit_plan.parse_plan(
        json.dumps({"steps": ["Take out the drums"], "remove": ["Drums", "kazoo"], "style": "x"})
    )
    assert (plan.remove, plan.keep, plan.style) == (("drums",), (), None)
    both = edit_plan.parse_plan(json.dumps({"steps": ["x"], "remove": "bass", "keep": ["vocals"]}))
    assert (both.remove, both.keep) == (("bass",), ())
