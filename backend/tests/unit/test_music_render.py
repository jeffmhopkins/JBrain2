"""On-box music through the shared render core (docs/plans/MUSIC_GEN_PLAN.md): the request's
validation and defaults, the installed gate, the co-load refusal, the row it stores, the
ComfyUI graph the driver fills, and the debug probe's speed reading. FakeImageGen, no network."""

import asyncio
import contextlib
import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from jbrain import model_calls
from jbrain.api import debug_image
from jbrain.db.session import SessionContext
from jbrain.image_gen import catalog
from jbrain.image_gen.comfyui import (
    INSTRUMENTAL_LYRICS,
    ComfyUiImageGen,
    ImageGenUnsupported,
    MusicSpec,
)
from jbrain.image_gen.fake import FAKE_MP3, FakeImageGen
from jbrain.image_gen.render import (
    MUSIC_DEFAULT_BPM,
    MUSIC_DEFAULT_KEY,
    MUSIC_MODEL,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
    length_gb,
    music_need_gb,
)
from jbrain.models.music import GeneratedMusic
from tests.unit.fakes import FakeComfyUiGateway

_OWNER = SessionContext(principal_id="owner-1", principal_kind="owner")
PRINCIPAL: Any = SimpleNamespace(kind="debug")


class _Blobs:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        self.blobs[digest] = data
        return digest


class _MusicRepo:
    def __init__(self) -> None:
        self.inserted: dict | None = None

    async def insert(self, session: object, **kw: object) -> GeneratedMusic:
        self.inserted = dict(kw)
        kw.pop("window", None)
        kw["id"] = kw.pop("row_id", None) or uuid.uuid4()
        return GeneratedMusic(**kw)  # type: ignore[arg-type]


class _ImageRepo:
    async def insert(self, session: object, **kw: object) -> object:
        return SimpleNamespace(**kw)


@pytest.fixture(autouse=True)
def _no_db_or_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    import jbrain.image_gen.render as render_mod

    class _Scoped:
        def __init__(self, _maker: object, _ctx: object) -> None: ...

        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(render_mod, "scoped_session", _Scoped)
    monkeypatch.setattr("jbrain.llm.local_weights.drop_image_model_page_cache", lambda _d: 0.0)


def _provision(root: Path, *model_ids: str) -> str:
    files = [
        f
        for mid in (model_ids or (MUSIC_MODEL,))
        for f in catalog.get(mid).files  # type: ignore[union-attr]
    ]
    for f in files:
        (root / f.dest_subdir).mkdir(parents=True, exist_ok=True)
        (root / f.dest_subdir / Path(f.repo_path).name).write_bytes(b"w")
    return str(root)


async def _no_sleep(_: float) -> None:
    return None


async def _hang(seconds: float) -> None:
    """Short polls return; the idle unload's long sleep never does, so the model stays warm."""
    if seconds >= 300:
        await asyncio.Event().wait()


def _service(
    models_dir: str,
    *,
    free_gb: float = 60.0,
    imagegen: object | None = None,
    gateway: FakeComfyUiGateway | None = None,
    idle_unload_s: float = 0.0,
    sleep: Any = None,
    off: frozenset[str] | None = None,
) -> tuple[ImageRenderService, FakeImageGen, _MusicRepo, _Blobs]:
    fake = imagegen or FakeImageGen()
    repo, blobs = _MusicRepo(), _Blobs()
    svc = ImageRenderService(
        fake,  # type: ignore[arg-type]
        blobs,  # type: ignore[arg-type]
        _ImageRepo(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        gateway or FakeComfyUiGateway(),
        models_dir,
        music_repo=repo,  # type: ignore[arg-type]
        read_memory=lambda: (121.0, 121.0 - free_gb),
        floor_gb=6.0,
        idle_unload_s=idle_unload_s,
        sleep=sleep or _no_sleep,
        models_off_loader=None if off is None else _off(off),
    )
    return svc, fake, repo, blobs  # type: ignore[return-value]


def _off(ids: frozenset[str]) -> Any:
    async def load() -> frozenset[str]:
        return ids

    return load


async def test_a_track_renders_with_defaults_and_is_stored(tmp_path: Path) -> None:
    svc, fake, repo, blobs = _service(_provision(tmp_path))
    row = await svc.music(_OWNER, prompt="  ambient drones  ", duration_s=30, seed=5)
    spec = fake.last_music
    assert spec is not None
    assert (spec.prompt, spec.duration_s, spec.seed) == ("ambient drones", 30.0, 5)
    assert (spec.bpm, spec.keyscale, spec.timesignature) == (
        MUSIC_DEFAULT_BPM,
        MUSIC_DEFAULT_KEY,
        "4",
    )
    assert spec.steps == 8 and spec.model == MUSIC_MODEL
    assert repo.inserted is not None
    assert repo.inserted["media_type"] == "audio/mpeg"
    assert blobs.blobs[repo.inserted["blob_sha256"]] == FAKE_MP3
    assert row.bpm == MUSIC_DEFAULT_BPM and row.render_seconds >= 0
    assert (spec.lyrics, spec.language) == ("", "en")
    assert (repo.inserted["lyrics"], repo.inserted["language"]) == ("", "en")


async def test_a_track_is_stamped_with_the_agent_session_that_asked(tmp_path: Path) -> None:
    """A builder's track is its crew's (BUILDER_AGENTS_PLAN B4a)."""
    svc, _, repo, _ = _service(_provision(tmp_path))
    await svc.music(_OWNER, prompt="drones", duration_s=30, agent_session_id="child-1")
    assert repo.inserted is not None and repo.inserted["agent_session_id"] == "child-1"


async def test_a_chat_render_stores_its_track_under_the_id_it_named(tmp_path: Path) -> None:
    """A background render's card names the row before it exists (agent/musicrenders.py)."""
    svc, _, repo, _ = _service(_provision(tmp_path))
    named = uuid.uuid4()
    row = await svc.music(_OWNER, prompt="drones", duration_s=30, row_id=named)
    assert repo.inserted is not None and repo.inserted["row_id"] == named and row.id == named


async def test_an_ace_track_with_no_length_renders_the_default(tmp_path: Path) -> None:
    """A null length means "the model chooses" only for YuE2; ACE-Step needs one."""
    svc, fake, repo, _ = _service(_provision(tmp_path))
    await svc.music(_OWNER, prompt="ambient", duration_s=None)
    assert fake.last_music is not None and fake.last_music.duration_s == 60.0
    assert repo.inserted is not None and repo.inserted["duration_s"] == 60.0


async def test_lyrics_and_their_language_reach_the_render_and_the_row(tmp_path: Path) -> None:
    svc, fake, repo, _ = _service(_provision(tmp_path))
    await svc.music(
        _OWNER, prompt="synthpop", duration_s=30, lyrics="  [verse]\nStars  ", language="ja"
    )
    assert fake.last_music is not None
    assert (fake.last_music.lyrics, fake.last_music.language) == ("[verse]\nStars", "ja")
    assert repo.inserted is not None
    assert (repo.inserted["lyrics"], repo.inserted["language"]) == ("[verse]\nStars", "ja")


async def test_the_callers_tempo_key_and_metre_are_used(tmp_path: Path) -> None:
    svc, fake, _, _ = _service(_provision(tmp_path))
    await svc.music(
        _OWNER, prompt="combat", duration_s=60, bpm=150, keyscale="F# minor", timesignature="6"
    )
    assert fake.last_music is not None
    assert (fake.last_music.bpm, fake.last_music.keyscale, fake.last_music.timesignature) == (
        150,
        "F# minor",
        "6",
    )


@pytest.mark.parametrize(
    ("kw", "match"),
    [
        ({"prompt": " "}, "prompt"),
        ({"duration_s": 5}, "length"),
        ({"duration_s": 600}, "length"),
        ({"bpm": 20}, "bpm"),
        ({"keyscale": "H minor"}, "key"),
        ({"timesignature": "5"}, "time signature"),
        ({"seed": -1}, "seed"),
        ({"language": "xx"}, "language"),
        ({"model": "flux2-klein-4b"}, "music model"),
    ],
)
async def test_a_bad_request_is_refused_before_any_render(
    tmp_path: Path, kw: dict, match: str
) -> None:
    svc, fake, _, _ = _service(_provision(tmp_path))
    args: dict[str, Any] = {"prompt": "ambient", "duration_s": 30.0, **kw}
    with pytest.raises(RenderValidationError, match=match):
        await svc.music(_OWNER, **args)
    assert fake.last_music is None


async def test_xl_renders_through_its_own_graph_and_budget(tmp_path: Path) -> None:
    svc, fake, repo, _ = _service(_provision(tmp_path, "ace-step-1.5-xl-turbo"), free_gb=40.0)
    await svc.music(_OWNER, prompt="orchestral", duration_s=30, model="ace-step-1.5-xl-turbo")
    assert fake.last_music is not None and fake.last_music.model == "ace-step-1.5-xl-turbo"
    assert repo.inserted is not None and repo.inserted["model"] == "ace-step-1.5-xl-turbo"


async def test_xl_without_its_weights_names_xl_and_its_size(tmp_path: Path) -> None:
    # Only the standard model is on disk: asking for XL must not fall back to it.
    svc, fake, _, _ = _service(_provision(tmp_path))
    with pytest.raises(ModelNotInstalledError, match=r"ACE-Step 1\.5 XL\).*~18 GB"):
        await svc.music(_OWNER, prompt="ambient", duration_s=30, model="ace-step-1.5-xl-turbo")
    assert fake.last_music is None


async def test_without_its_weights_the_message_names_the_music_model(tmp_path: Path) -> None:
    svc, fake, _, _ = _service(str(tmp_path))
    with pytest.raises(ModelNotInstalledError, match="ACE-Step") as exc:
        await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert "Ops → Update" in str(exc.value)
    assert fake.last_music is None


async def test_no_room_beside_the_llm_is_refused_with_the_numbers(tmp_path: Path) -> None:
    svc, fake, _, _ = _service(_provision(tmp_path), free_gb=10.0)
    with pytest.raises(NoRoomError, match="this track needs about 19 GB"):
        await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert fake.last_music is None


async def test_the_driver_fills_the_ace_step_graph() -> None:
    """Every knob lands on the node the graph reads it from, and the save node's audio output
    is the file fetched back."""
    submitted: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            submitted.append(json.loads(request.content)["prompt"])
            return httpx.Response(200, json={"prompt_id": "p1"})
        if request.url.path == "/history/p1":
            out = {"10": {"audio": [{"filename": "music_00001_.mp3", "subfolder": "jbrain"}]}}
            return httpx.Response(200, json={"p1": {"outputs": out}})
        if request.url.path == "/view":
            assert request.url.params["filename"] == "music_00001_.mp3"
            return httpx.Response(200, content=FAKE_MP3)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gen = ComfyUiImageGen("http://comfyui:8188", client, sleep=_no_sleep)
        spec = MusicSpec(
            prompt="tension, strings",
            duration_s=45.0,
            bpm=110,
            keyscale="C minor",
            timesignature="3",
            steps=8,
            seed=77,
            model=MUSIC_MODEL,
        )
        assert await gen.generate_music(spec) == FAKE_MP3
    (graph,) = submitted
    encode = graph["5"]["inputs"]
    assert encode["tags"] == "tension, strings" and encode["lyrics"] == INSTRUMENTAL_LYRICS
    assert (encode["bpm"], encode["duration"], encode["keyscale"]) == (110, 45.0, "C minor")
    assert (encode["timesignature"], encode["seed"]) == ("3", 77)
    assert encode["language"] == "en"
    assert graph["7"]["inputs"]["seconds"] == 45.0
    assert (graph["8"]["inputs"]["seed"], graph["8"]["inputs"]["steps"]) == (77, 8)


async def test_the_driver_sends_lyrics_when_the_track_sings() -> None:
    submitted: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/prompt":
            submitted.append(json.loads(request.content)["prompt"])
            return httpx.Response(200, json={"prompt_id": "p1"})
        if request.url.path == "/history/p1":
            out = {"10": {"audio": [{"filename": "m.mp3", "subfolder": "jbrain"}]}}
            return httpx.Response(200, json={"p1": {"outputs": out}})
        return httpx.Response(200, content=FAKE_MP3)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gen = ComfyUiImageGen("http://comfyui:8188", client, sleep=_no_sleep)
        spec = MusicSpec(
            prompt="folk",
            duration_s=30.0,
            bpm=90,
            keyscale="G major",
            timesignature="4",
            steps=8,
            seed=1,
            model=MUSIC_MODEL,
            lyrics="[chorus]\nla la",
            language="es",
        )
        await gen.generate_music(spec)
    encode = submitted[0]["5"]["inputs"]
    assert encode["tags"] == "folk, vocals"
    assert (encode["lyrics"], encode["language"]) == ("[chorus]\nla la", "es")


async def test_the_music_probe_reports_speed_and_stores_nothing(tmp_path: Path) -> None:
    svc, _, repo, blobs = _service(_provision(tmp_path))
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(image_render=svc)), state=SimpleNamespace()
    )
    body = debug_image.MusicProbeRequest(duration_s=30, seed=3, include_audio=True)
    out = await debug_image.music_probe(body, request, PRINCIPAL)
    assert (out.model, out.duration_s, out.seed) == (MUSIC_MODEL, 30.0, 3)
    assert out.coload_gb == 18.5 and out.need_gb == 18.6 and out.audio_base64
    assert out.realtime_factor >= 0
    assert repo.inserted is None and blobs.blobs == {}


async def test_the_music_probe_passes_lyrics_and_the_model(tmp_path: Path) -> None:
    svc, fake, _, _ = _service(_provision(tmp_path, "ace-step-1.5-xl-turbo"), free_gb=40.0)
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(image_render=svc)), state=SimpleNamespace()
    )
    body = debug_image.MusicProbeRequest(
        duration_s=30, lyrics="[verse]\nhi", language="de", model="ace-step-1.5-xl-turbo"
    )
    out = await debug_image.music_probe(body, request, PRINCIPAL)
    assert fake.last_music is not None
    assert (fake.last_music.lyrics, fake.last_music.language) == ("[verse]\nhi", "de")
    assert out.model == "ace-step-1.5-xl-turbo" and out.coload_gb == 28.0


async def test_the_music_probe_maps_errors(tmp_path: Path) -> None:
    off: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()), state=SimpleNamespace()
    )
    with pytest.raises(HTTPException) as exc:
        await debug_image.music_probe(debug_image.MusicProbeRequest(), off, PRINCIPAL)
    assert exc.value.status_code == 409

    svc, _, _, _ = _service(_provision(tmp_path), free_gb=10.0)
    tight: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(image_render=svc)), state=SimpleNamespace()
    )
    with pytest.raises(HTTPException) as exc:
        await debug_image.music_probe(debug_image.MusicProbeRequest(), tight, PRINCIPAL)
    assert exc.value.status_code == 503

    bad = debug_image.MusicProbeRequest(duration_s=1)
    svc, _, _, _ = _service(_provision(tmp_path))
    ok: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(image_render=svc)), state=SimpleNamespace()
    )
    with pytest.raises(HTTPException) as exc:
        await debug_image.music_probe(bad, ok, PRINCIPAL)
    assert exc.value.status_code == 400


async def test_a_random_track_seed_survives_a_javascript_number(tmp_path: Path) -> None:
    """The launcher's Reuse sends the seed back as a JS number: exact only below 2**53."""
    svc, fake, _, _ = _service(_provision(tmp_path))
    for _ in range(20):
        await svc.music(_OWNER, prompt="ambient", duration_s=30)
        assert fake.last_music is not None and fake.last_music.seed < 2**53
    with pytest.raises(RenderValidationError, match="seed"):
        await svc.music(_OWNER, prompt="ambient", duration_s=30, seed=2**53)


async def test_switching_models_frees_the_other_warm_model_first(tmp_path: Path) -> None:
    """klein warm before a track (or a track before a picture): the render needs none of the
    other model's weights, so it is freed rather than counted against the room."""
    gateway = FakeComfyUiGateway()

    async def sleep(seconds: float) -> None:
        # The watchdog's 1 s ticks pass; the 300 s keep-warm timer never comes due here.
        if seconds >= 300:
            await asyncio.Event().wait()

    svc, _, _, _ = _service(
        _provision(tmp_path, MUSIC_MODEL, "flux2-klein-4b"),
        gateway=gateway,
        idle_unload_s=300,
        sleep=sleep,
    )
    await svc.generate(_OWNER, prompt="a ship", aspect="square", resolution="tiny")
    assert gateway.frees == [], "klein stays warm on its keep-warm timer"
    await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert len(gateway.frees) == 1, "klein freed before the track was admitted"
    await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert len(gateway.frees) == 1, "the same model warm is kept"


async def test_render_seconds_are_the_render_alone(tmp_path: Path) -> None:
    svc, _, repo, _ = _service(_provision(tmp_path))
    await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert repo.inserted is not None and repo.inserted["render_seconds"] >= 0.0


async def test_a_freed_model_is_waited_for_before_admission(tmp_path: Path) -> None:
    """ComfyUI's /free unloads a moment after it answers: the track is admitted once the
    room shows, not refused against klein's departing weights."""
    gateway = FakeComfyUiGateway()
    readings: list[float] = []

    def read() -> tuple[float, float]:
        # Tight until the free has been asked for, then the room comes back two reads later.
        free = 10.0 if len(gateway.frees) == 0 or len(readings) < 3 else 60.0
        if gateway.frees:
            readings.append(free)
        return 121.0, 121.0 - free

    async def sleep(seconds: float) -> None:
        if seconds >= 300:
            await asyncio.Event().wait()

    fake = FakeImageGen()
    svc = ImageRenderService(
        fake,
        _Blobs(),  # type: ignore[arg-type]
        _ImageRepo(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        gateway,
        _provision(tmp_path, MUSIC_MODEL, "flux2-klein-4b"),
        music_repo=_MusicRepo(),  # type: ignore[arg-type]
        read_memory=lambda: (121.0, 61.0),
        floor_gb=6.0,
        idle_unload_s=300,
        sleep=sleep,
    )
    await svc.generate(_OWNER, prompt="a ship", aspect="square", resolution="tiny")
    svc._read_memory = read
    await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert fake.last_music is not None and len(gateway.frees) == 1


async def test_a_longer_track_needs_more_room(tmp_path: Path) -> None:
    """Admission grows with the track: a 4 min render used to be sized like a 10 s one, and a
    3 min track took the box down (2026-12-14). 18.9 GB above the floor fits 30 s (18.55 GB)
    but not 8 min (19.3 GB), and the refusal says a shorter one needs less."""
    standard = catalog.get(MUSIC_MODEL)
    assert standard is not None
    assert length_gb(standard, 480) == pytest.approx(0.8)
    assert music_need_gb(standard, 30) == pytest.approx(18.55)
    svc, fake, _, _ = _service(_provision(tmp_path), free_gb=24.9)
    with pytest.raises(NoRoomError, match="needs about 20 GB. A shorter track needs less"):
        await svc.music(_OWNER, prompt="ambient", duration_s=480)
    assert fake.last_music is None
    await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert fake.last_music is not None


async def test_an_8_min_xl_track_fits_the_room_beside_gufo(tmp_path: Path) -> None:
    """XL peaked at 26.9 GB for 30 s (2026-12-23), so the 26.1 GB above the floor that once held
    a 3 min track would now stop it part way: it is refused there. An 8 min one peaked at
    21.2 GB (2026-12-28), so the 29.9 GB above the floor that refused it that night fits it."""
    xl_id = "ace-step-1.5-xl-turbo"
    xl = catalog.get(xl_id)
    assert xl is not None
    assert music_need_gb(xl, 180) == pytest.approx(28.3)
    assert music_need_gb(xl, 480) == pytest.approx(28.8)
    svc, fake, _, _ = _service(_provision(tmp_path, xl_id), free_gb=32.1)
    with pytest.raises(NoRoomError, match="needs about 29 GB"):
        await svc.music(_OWNER, prompt="ambient", duration_s=180, model=xl_id)
    svc._read_memory = lambda: (121.0, 121.0 - 35.9)
    await svc.music(_OWNER, prompt="ambient", duration_s=480, model=xl_id)
    assert fake.last_music is not None and fake.last_music.duration_s == 480


async def test_warm_weights_still_need_room_for_the_render_itself(tmp_path: Path) -> None:
    """A warm sung XL track measured 5.9 GB more than its weights on the box: a warm render is
    never admitted on nothing just because its weights are loaded."""
    xl_id = "ace-step-1.5-xl-turbo"
    svc, fake, _, _ = _service(
        _provision(tmp_path, xl_id), free_gb=60.0, idle_unload_s=600, sleep=_hang
    )
    await svc.music(_OWNER, prompt="ambient", duration_s=30, model=xl_id)
    svc._read_memory = lambda: (121.0, 121.0 - 12.0)
    with pytest.raises(NoRoomError, match="needs about 10 GB"):
        await svc.music(_OWNER, prompt="ambient", duration_s=60, model=xl_id)


async def test_xl_costs_more_than_standard() -> None:
    xl, standard = catalog.get("ace-step-1.5-xl-turbo"), catalog.get(MUSIC_MODEL)
    assert xl is not None and standard is not None
    assert xl.coload_gb > standard.coload_gb
    assert xl.coload_gb_per_min >= standard.coload_gb_per_min > 0
    assert all(m.coload_gb_per_min == 0 for m in catalog.CATALOG if m.kind != "music")


def _music_spec(duration_s: float) -> MusicSpec:
    return MusicSpec(
        prompt="drone",
        duration_s=duration_s,
        bpm=90,
        keyscale="D minor",
        timesignature="4",
        steps=8,
        seed=1,
        model=MUSIC_MODEL,
    )


def _audio_handler(submitted: list[dict], asked: list[str], *, tiled: bool | str | None):
    """A ComfyUI that has the tiled decoder (True), lacks it (False) or can't say (None)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/object_info/"):
            asked.append(request.url.path)
            if tiled is None:
                return httpx.Response(500)
            if tiled == "down":
                raise httpx.ConnectError("refused")
            node = request.url.path.rsplit("/", 1)[1]
            return httpx.Response(200, json={node: {"input": {}}} if tiled else {})
        if request.url.path == "/prompt":
            submitted.append(json.loads(request.content)["prompt"])
            return httpx.Response(200, json={"prompt_id": "p1"})
        if request.url.path == "/history/p1":
            out = {"10": {"audio": [{"filename": "m.mp3", "subfolder": "jbrain"}]}}
            return httpx.Response(200, json={"p1": {"outputs": out}})
        return httpx.Response(200, content=FAKE_MP3)

    return handler


async def test_the_driver_decodes_in_tiles_where_comfyui_can() -> None:
    """The one-pass decode of a 3 min track is what hung the box: where ComfyUI has the tiled
    decoder the graph uses it, and the answer is asked once per process."""
    submitted: list[dict] = []
    asked: list[str] = []
    handler = _audio_handler(submitted, asked, tiled=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gen = ComfyUiImageGen("http://comfyui:8188", client, sleep=_no_sleep)
        await gen.generate_music(_music_spec(180.0))
        await gen.generate_music(_music_spec(30.0))
    decode = submitted[0]["9"]
    assert decode["class_type"] == "VAEDecodeAudioTiled"
    assert (decode["inputs"]["tile_size"], decode["inputs"]["overlap"]) == (512, 64)
    assert decode["inputs"]["samples"] == ["8", 0] and decode["inputs"]["vae"] == ["3", 0]
    assert asked == ["/object_info/VAEDecodeAudioTiled"]


async def test_without_the_tiled_decoder_only_short_tracks_render() -> None:
    submitted: list[dict] = []
    asked: list[str] = []
    handler = _audio_handler(submitted, asked, tiled=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gen = ComfyUiImageGen("http://comfyui:8188", client, sleep=_no_sleep)
        await gen.generate_music(_music_spec(60.0))
        with pytest.raises(ImageGenUnsupported, match="longer than 60 s"):
            await gen.generate_music(_music_spec(61.0))
    assert len(submitted) == 1 and submitted[0]["9"]["class_type"] == "VAEDecodeAudio"


async def test_an_unreadable_node_list_is_asked_again() -> None:
    submitted: list[dict] = []
    asked: list[str] = []
    handler = _audio_handler(submitted, asked, tiled=None)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gen = ComfyUiImageGen("http://comfyui:8188", client, sleep=_no_sleep)
        await gen.generate_music(_music_spec(30.0))
        await gen.generate_music(_music_spec(30.0))
    assert len(asked) == 2


async def test_an_unsupported_track_is_a_clean_400_and_a_tool_answer(tmp_path: Path) -> None:
    from jbrain.agent.musicmaketools import _failure
    from jbrain.api.music_render import classify

    exc = ImageGenUnsupported("tracks longer than 60 s are refused")
    assert classify(exc) == (400, "tracks longer than 60 s are refused")
    assert _failure(exc) == "tracks longer than 60 s are refused"


async def test_an_unreachable_comfyui_is_a_failure_not_an_old_one() -> None:
    from jbrain.image_gen.comfyui import ImageGenError

    submitted: list[dict] = []
    handler = _audio_handler(submitted, [], tiled="down")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gen = ComfyUiImageGen("http://comfyui:8188", client, sleep=_no_sleep)
        with pytest.raises(ImageGenError, match="could not reach") as exc:
            await gen.generate_music(_music_spec(180.0))
    assert not isinstance(exc.value, ImageGenUnsupported) and submitted == []


def test_a_sung_track_names_its_voice_and_its_section() -> None:
    """Plain lines under a caption with no voice in it came back instrumental (2026-12-14)."""
    from jbrain.image_gen.comfyui import sung_caption, sung_lyrics

    assert sung_caption("Children's", "twinkle") == "Children's, vocals"
    assert sung_caption("folk, ", "la") == "folk, vocals"
    assert sung_caption("", "la") == "vocals"
    assert sung_caption("folk, female breathy vocal", "la") == "folk, female breathy vocal"
    assert sung_caption("choir, organ", "la") == "choir, organ"
    assert sung_caption("ambient pads", None) == "ambient pads"
    assert sung_caption("ambient pads", "[Intro - ambient]\n\n[Outro]") == "ambient pads"
    assert sung_caption("ambient pads", "[Instrumental]") == "ambient pads"
    assert sung_caption("folk, male vocalist", "la") == "folk, male vocalist"
    assert sung_caption("a cappella", "la") == "a cappella"
    # Words that only start like a voice word are not one.
    assert sung_caption("rapid single", "la") == "rapid single, vocals"
    assert sung_lyrics("twinkle\nlittle star") == "[Verse]\ntwinkle\nlittle star"
    assert sung_lyrics("[chorus]\nla la") == "[chorus]\nla la"
    assert sung_lyrics("  [Verse 1]\nhi") == "  [Verse 1]\nhi"


def test_a_long_track_gets_a_longer_render_timeout() -> None:
    from jbrain.image_gen.comfyui import DEFAULT_TIMEOUT, music_timeout

    # A minute of audio keeps the image bound; eight minutes gets room past a cold XL load.
    assert music_timeout(60) == DEFAULT_TIMEOUT
    assert music_timeout(480) == 480 * 3 + 240
    # The box's configured wait (30 min) is a floor, never shortened.
    assert music_timeout(480, 1800.0) == 1800.0


async def test_a_background_probe_is_polled_to_its_numbers(tmp_path: Path) -> None:
    svc, _, _, _ = _service(_provision(tmp_path))
    request: Any = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(image_render=svc)), state=SimpleNamespace()
    )
    job = await debug_image.start_music_probe(
        debug_image.MusicProbeRequest(duration_s=30, seed=5), request, PRINCIPAL
    )
    assert job.state == "running"
    with pytest.raises(HTTPException) as busy:
        await debug_image.start_music_probe(debug_image.MusicProbeRequest(), request, PRINCIPAL)
    assert busy.value.status_code == 409
    await asyncio.gather(*debug_image._PROBE_TASKS)  # noqa: SLF001 - let the probe land
    done = await debug_image.music_probe_status(job.id, PRINCIPAL)
    assert done.state == "done" and done.result is not None and done.result.seed == 5

    bad = await debug_image.start_music_probe(
        debug_image.MusicProbeRequest(duration_s=1), request, PRINCIPAL
    )
    await asyncio.gather(*debug_image._PROBE_TASKS)  # noqa: SLF001
    failed = await debug_image.music_probe_status(bad.id, PRINCIPAL)
    assert (failed.state, failed.status) == ("failed", 400)
    with pytest.raises(HTTPException) as exc:
        await debug_image.music_probe_status("nope", PRINCIPAL)
    assert exc.value.status_code == 404


async def test_free_now_frees_a_warm_model_at_once(tmp_path: Path) -> None:
    """A render that borrowed the LLM's memory frees its model as it ends, not after the
    keep-warm timer, so the language model finds its room to reload."""
    gateway = FakeComfyUiGateway()
    svc, _, _, _ = _service(_provision(tmp_path), gateway=gateway, idle_unload_s=600, sleep=_hang)
    await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert gateway.frees == []
    await svc.free_now()
    assert len(gateway.frees) == 1 and svc._warm is None
    await svc.free_now()
    assert len(gateway.frees) == 1, "nothing warm, nothing to free"


_XL = "ace-step-1.5-xl-turbo"


async def test_a_model_switched_off_is_refused_before_any_spend(tmp_path: Path) -> None:
    """The owner's Settings switch (2026-12-20): weights on disk, but no render uses it."""
    svc, fake, repo, _ = _service(_provision(tmp_path, MUSIC_MODEL, _XL), off=frozenset({_XL}))
    with pytest.raises(RenderValidationError, match="switched off in Settings"):
        await svc.music(_OWNER, prompt="ambient", duration_s=30, model=_XL)
    assert fake.last_music is None and repo.inserted is None


async def test_a_blank_model_takes_the_first_ace_step_model_switched_on(tmp_path: Path) -> None:
    svc, fake, _, _ = _service(_provision(tmp_path, MUSIC_MODEL, _XL), off=frozenset({MUSIC_MODEL}))
    await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert fake.last_music is not None and fake.last_music.model == _XL


async def test_both_ace_step_models_off_refuse_a_blank_model(tmp_path: Path) -> None:
    svc, fake, _, _ = _service(
        _provision(tmp_path, MUSIC_MODEL, _XL), off=frozenset({MUSIC_MODEL, _XL})
    )
    with pytest.raises(RenderValidationError, match="Both ACE-Step music models"):
        await svc.music(_OWNER, prompt="ambient", duration_s=30)
    assert fake.last_music is None


async def test_the_switches_are_read_per_request(tmp_path: Path) -> None:
    """Switched back on in Settings, the very next render uses it: no restart."""
    current: set[str] = {_XL}

    async def load() -> frozenset[str]:
        return frozenset(current)

    svc, fake, _, _ = _service(_provision(tmp_path, MUSIC_MODEL, _XL))
    svc._models_off_loader = load
    with pytest.raises(RenderValidationError):
        await svc.music(_OWNER, prompt="ambient", duration_s=30, model=_XL)
    current.clear()
    await svc.music(_OWNER, prompt="ambient", duration_s=30, model=_XL)
    assert fake.last_music is not None and fake.last_music.model == _XL


async def test_an_unreadable_switch_setting_leaves_every_model_on(tmp_path: Path) -> None:
    async def broken() -> frozenset[str]:
        raise RuntimeError("db down")

    svc, fake, _, _ = _service(_provision(tmp_path, MUSIC_MODEL, _XL))
    svc._models_off_loader = broken
    assert await svc.models_off() == frozenset()
    await svc.music(_OWNER, prompt="ambient", duration_s=30, model=_XL)
    assert fake.last_music is not None


async def test_usable_music_models_are_installed_switched_on_and_wired(tmp_path: Path) -> None:
    """ACE-Step first; YuE2 only with its weights and its Gufo service wired, which this
    service has not got."""
    svc, _, _, _ = _service(
        _provision(tmp_path, MUSIC_MODEL, _XL, "yue2-3b"), off=frozenset({MUSIC_MODEL})
    )
    assert await svc.usable_music_models() == [_XL]
    svc2, _, _, _ = _service(_provision(tmp_path / "b", MUSIC_MODEL))
    assert await svc2.usable_music_models() == [MUSIC_MODEL]


async def test_a_track_is_listed_on_box_vitals_with_its_style_and_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A track is a Music render on Box vitals, its prompt the style and the words it sings."""
    seen: list[dict[str, Any]] = []

    @contextlib.asynccontextmanager
    async def track(caller: str, label: str, **kw: Any) -> AsyncIterator[None]:
        seen.append({"caller": caller, **kw})
        yield

    monkeypatch.setattr(model_calls, "track", track)
    svc, _, _, _ = _service(_provision(tmp_path))
    await svc.music(_OWNER, prompt="drones", duration_s=30, lyrics="la la")
    (call,) = seen
    assert (call["caller"], call["kind"], call["activity"]) == (
        model_calls.RENDER,
        "music render",
        model_calls.MUSIC,
    )
    assert call["prompt"] == "drones\n\nLyrics:\nla la"
    assert call["model"] == MUSIC_MODEL
