"""YuE2 in the render core (docs/plans/YUE2_MUSIC_PLAN.md §3, Y0): its spec, and the backend
switch, under which a ComfyUI model and a YuE2 process are each freed, interrupted and released
through their own backend."""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import debug_image
from jbrain.db.session import SessionContext
from jbrain.image_gen import catalog
from jbrain.image_gen import render as render_module
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted, OnProgress
from jbrain.image_gen.fake import FAKE_MP3, FakeGufoMusic, FakeImageGen
from jbrain.image_gen.gufo_music import GufoMusicMemoryError, GufoMusicResult, GufoMusicSpec
from jbrain.image_gen.render import (
    GEN_MODEL,
    ImageRenderService,
    NoRoomError,
    RenderValidationError,
)
from jbrain.image_gen.weights import REVISION_MARKER
from jbrain.models.music import GeneratedMusic
from tests.unit.fakes import FakeComfyUiGateway

YUE2 = "yue2-3b"
_TOTAL_GB = 121.0
_FLOOR_GB = 6.0
PRINCIPAL: Any = SimpleNamespace(kind="debug")


class _Memory:
    """llama-swap's view of YuE2: whether it holds the process, and each unload."""

    def __init__(self, running: bool = False) -> None:
        self.running = running
        self.unloads = 0

    async def unload_if_running(self) -> bool:
        if not self.running:
            return False
        self.unloads += 1
        self.running = False
        return True


class _LoadingGufo(FakeGufoMusic):
    """A song that loads YuE2's process when it starts, as llama-swap does on the first call."""

    def __init__(self, memory: _Memory) -> None:
        super().__init__()
        self.memory = memory

    async def generate(
        self, spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult:
        self.memory.running = True
        return await super().generate(spec, on_progress)


@pytest.fixture(autouse=True)
def _no_cache_drops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jbrain.llm.local_weights.drop_image_model_page_cache", lambda _d: 0.0)


def _provision(root: Path, model_id: str) -> None:
    model = catalog.get(model_id)
    assert model is not None
    for f in model.files:
        folder = root / f.dest_subdir
        folder.mkdir(parents=True, exist_ok=True)
        (folder / Path(f.repo_path).name).write_bytes(b"w")
        if f.revision:
            (folder / REVISION_MARKER).write_text(f"{f.hf_repo}@{f.revision}")


def _free(*free_gb: float) -> Callable[[], tuple[float, float] | None]:
    values = list(free_gb)

    def read() -> tuple[float, float]:
        free = values.pop(0) if len(values) > 1 else values[0]
        return _TOTAL_GB, _TOTAL_GB - free

    return read


async def _tick(_: float) -> None:
    await asyncio.sleep(0)


def _keep(seconds: float) -> Callable[[], Awaitable[float]]:
    async def load() -> float:
        return seconds

    return load


def _service(
    root: Path,
    *,
    gufo: FakeGufoMusic | None = None,
    memory: _Memory | None = None,
    keep_s: float = 0.0,
    read_memory: Callable[[], tuple[float, float] | None] | None = None,
) -> tuple[ImageRenderService, FakeComfyUiGateway, FakeGufoMusic, _Memory]:
    _provision(root, YUE2)
    _provision(root, GEN_MODEL)
    memory = memory or _Memory()
    gufo = gufo or _LoadingGufo(memory)
    comfy = FakeComfyUiGateway()
    svc = ImageRenderService(
        FakeImageGen(),
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        comfy,
        str(root),
        read_memory=read_memory or _free(80.0),
        floor_gb=_FLOOR_GB,
        keep_warm_loader=_keep(keep_s),
        sleep=_tick,
        gufo_music=gufo,
        gufo_memory=memory,
    )
    return svc, comfy, gufo, memory


async def test_a_song_folds_tempo_and_key_into_the_prompt(tmp_path: Path) -> None:
    svc, _, gufo, _ = _service(tmp_path)
    result, spec, stats = await svc.render_gufo_music(
        prompt="warm piano pop",
        lyrics="[Verse]\nla",
        bpm=88,
        keyscale="D minor",
        duration_s=90.0,
        seed=5,
        allow_probe_only=True,
    )
    assert spec.prompt == "warm piano pop, 88 BPM, D minor"
    assert spec.max_duration_s == 90.0 and spec.seed == 5 and spec.steps == 32
    assert gufo.last == spec
    assert result.duration_s == 42.0 and stats.model == YUE2


@pytest.mark.usefixtures("yue2_probe_only")
async def test_a_probe_only_model_renders_only_for_the_probe(tmp_path: Path) -> None:
    """The Music screen, the tool and `/api/music` never pass `allow_probe_only`."""
    svc, _, gufo, _ = _service(tmp_path)
    with pytest.raises(RenderValidationError, match="isn't offered yet"):
        await svc.render_gufo_music(prompt="p")
    assert gufo.calls == 0


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"language": "ja"}, "English"),
        ({"duration_s": 400.0}, "between"),
        ({"duration_s": 5.0}, "between"),
        ({"bpm": 300}, "bpm"),
        ({"keyscale": "H minor"}, "key"),
        ({"prompt": "  "}, "prompt"),
    ],
)
async def test_what_yue2_cant_take_is_refused_before_any_spend(
    tmp_path: Path, kwargs: dict[str, object], message: str
) -> None:
    svc, comfy, gufo, memory = _service(tmp_path)
    args: dict[str, object] = {"prompt": "p", "allow_probe_only": True, **kwargs}
    with pytest.raises(RenderValidationError, match=message):
        await svc.render_gufo_music(**args)  # type: ignore[arg-type]
    assert gufo.calls == 0 and comfy.frees == [] and memory.unloads == 0


async def test_with_no_length_the_admission_is_sized_for_the_longest_song(
    tmp_path: Path,
) -> None:
    yue2 = catalog.get(YUE2)
    assert yue2 is not None
    longest = yue2.coload_gb + yue2.coload_gb_per_min * 6
    # Just short of that above the floor: a 3 min song would fit, an unbounded one doesn't.
    svc, _, gufo, _ = _service(tmp_path, read_memory=_free(_FLOOR_GB + longest - 1))
    with pytest.raises(NoRoomError):
        await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    await svc.render_gufo_music(prompt="p", duration_s=180.0, allow_probe_only=True)
    assert gufo.calls == 1


async def test_a_warm_comfyui_model_is_freed_before_a_song(tmp_path: Path) -> None:
    svc, comfy, _, _ = _service(tmp_path, keep_s=300.0)
    await svc.render_generate(prompt="a fox", aspect="square", resolution="tiny")
    frees_after_image = len(comfy.frees)
    await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert len(comfy.frees) > frees_after_image


async def test_a_warm_yue2_is_unloaded_before_an_image(tmp_path: Path) -> None:
    svc, _, _, memory = _service(tmp_path, keep_s=300.0)
    await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert memory.running and memory.unloads == 0
    await svc.render_generate(prompt="a fox", aspect="square", resolution="tiny")
    assert memory.unloads == 1 and not memory.running


async def test_a_song_stays_warm_on_the_keep_warm_setting_and_then_goes(tmp_path: Path) -> None:
    svc, _, _, memory = _service(tmp_path, keep_s=0.0)
    await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert memory.unloads == 1 and not memory.running


async def test_a_failed_cold_song_unloads_yue2_not_only_comfyui(tmp_path: Path) -> None:
    """`_warm` is set only on success, so a release keyed on it would free ComfyUI and leave
    the song process loaded with no timer."""
    memory = _Memory()
    gufo = _LoadingGufo(memory)
    gufo.fail = ImageGenError("YuE2 couldn't make the song: out of memory.")

    async def fail_after_load(
        spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult:
        memory.running = True
        raise ImageGenError("out of memory")

    gufo.generate = fail_after_load  # type: ignore[method-assign]
    svc, comfy, _, _ = _service(tmp_path, gufo=gufo, memory=memory, keep_s=300.0)
    with pytest.raises(ImageGenError):
        await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert memory.unloads == 1 and comfy.frees and comfy.interrupts == 0


async def test_nothing_is_unloaded_when_llama_swap_holds_no_yue2(tmp_path: Path) -> None:
    """Every call through llama-swap starts the process, so the core only unloads what is up."""
    memory = _Memory(running=False)
    svc, _, _, _ = _service(tmp_path, gufo=FakeGufoMusic(), memory=memory)
    await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    await svc.free_now()
    assert memory.unloads == 0


class _Blocking(FakeGufoMusic):
    """A song that runs until it is stopped, then reports the stop as the driver does."""

    def __init__(self, memory: _Memory) -> None:
        super().__init__()
        self.memory = memory
        self.started = asyncio.Event()
        self._stop = asyncio.Event()

    def stop(self) -> None:
        super().stop()
        self._stop.set()

    async def generate(
        self, spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult:
        self.memory.running = True
        self.started.set()
        await self._stop.wait()
        raise ImageGenInterrupted("The song was stopped. Nothing was saved.")


async def test_stop_reaches_a_song_through_its_own_backend(tmp_path: Path) -> None:
    memory = _Memory()
    gufo = _Blocking(memory)
    svc, comfy, _, _ = _service(tmp_path, gufo=gufo, memory=memory, keep_s=300.0)
    render = asyncio.create_task(svc.render_gufo_music(prompt="p", allow_probe_only=True))
    await gufo.started.wait()

    await svc.interrupt()

    with pytest.raises(ImageGenInterrupted):
        await render
    assert gufo.stopped and memory.unloads == 1
    assert comfy.interrupts == 0


async def test_stop_with_no_song_in_flight_interrupts_comfyui(tmp_path: Path) -> None:
    svc, comfy, _, memory = _service(tmp_path)
    await svc.interrupt()
    assert comfy.interrupts == 1 and memory.unloads == 0


async def test_settings_free_stops_a_song_and_unloads_it(tmp_path: Path) -> None:
    memory = _Memory()
    gufo = _Blocking(memory)
    svc, _, _, _ = _service(tmp_path, gufo=gufo, memory=memory, keep_s=300.0)
    render = asyncio.create_task(svc.render_gufo_music(prompt="p", allow_probe_only=True))
    await gufo.started.wait()

    await svc.free_for_settings()

    with pytest.raises(ImageGenInterrupted):
        await render
    assert gufo.stopped and not memory.running


async def test_removing_a_warm_yue2_unloads_it_first(tmp_path: Path) -> None:
    svc, _, _, memory = _service(tmp_path, keep_s=-1.0)
    await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert memory.running
    await svc.free_for_settings()
    assert memory.unloads == 1 and not memory.running


async def test_a_floor_stop_during_a_song_is_the_floor_refusal(tmp_path: Path) -> None:
    """The watchdog stops the song through its backend; the driver's stop then reads as the
    floor stop, never as a cancel the caller would mistake for the owner's Stop."""
    memory = _Memory()
    gufo = _Blocking(memory)
    yue2 = catalog.get(YUE2)
    assert yue2 is not None
    room = _FLOOR_GB + yue2.coload_gb + yue2.coload_gb_per_min * 6 + 1
    svc, _, _, _ = _service(
        tmp_path, gufo=gufo, memory=memory, read_memory=_free(room, room, _FLOOR_GB - 1)
    )
    with pytest.raises(NoRoomError, match="floor"):
        await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert gufo.stopped and memory.unloads >= 1


async def test_comfyuis_free_leaves_a_warm_song_on_record(tmp_path: Path) -> None:
    """Settings' ComfyUI free, stop or recreate frees nothing of YuE2's, so the core keeps
    knowing it is warm and still unloads it on its timer."""
    svc, _, _, memory = _service(tmp_path, keep_s=-1.0)
    await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    svc.mark_cold("comfyui")
    await svc.free_now()
    assert memory.unloads == 1


async def test_free_now_unloads_a_song_left_from_before_a_restart(tmp_path: Path) -> None:
    svc, _, _, memory = _service(tmp_path, memory=_Memory(running=True))
    await svc.free_now()
    assert memory.unloads == 1


async def test_a_box_without_the_service_refuses_a_song(tmp_path: Path) -> None:
    _provision(tmp_path, YUE2)
    svc = ImageRenderService(
        FakeImageGen(),
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        FakeComfyUiGateway(),
        str(tmp_path),
        read_memory=_free(80.0),
        sleep=_tick,
    )
    with pytest.raises(RenderValidationError, match="isn't set up"):
        await svc.render_gufo_music(prompt="p", allow_probe_only=True)


class _Gated(_LoadingGufo):
    """A song whose start waits on a gate, so a Stop can land after the core records it and
    before the driver sends anything."""

    def __init__(self, memory: _Memory) -> None:
        super().__init__(memory)
        self.armed = asyncio.Event()
        self.gate = asyncio.Event()

    def arm(self) -> None:
        super().arm()
        self.armed.set()

    async def generate(
        self, spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult:
        await self.gate.wait()
        return await super().generate(spec, on_progress)


async def test_a_stop_before_the_song_starts_still_stops_it(tmp_path: Path) -> None:
    memory = _Memory()
    gufo = _Gated(memory)
    svc, comfy, _, _ = _service(tmp_path, gufo=gufo, memory=memory, keep_s=300.0)
    render = asyncio.create_task(svc.render_gufo_music(prompt="p", allow_probe_only=True))
    await gufo.armed.wait()
    await asyncio.sleep(0)

    await svc.interrupt()
    gufo.gate.set()

    with pytest.raises(ImageGenInterrupted):
        await render
    assert comfy.interrupts == 0 and not memory.running


async def test_stop_only_tells_the_song_and_its_settle_unloads(tmp_path: Path) -> None:
    """An unload from the lock-free Stop could land after the song settled warm, or on the
    next song; only the settle, under the lock, unloads."""
    memory = _Memory()
    gufo = _Blocking(memory)
    svc, _, _, _ = _service(tmp_path, gufo=gufo, memory=memory, keep_s=300.0)
    render = asyncio.create_task(svc.render_gufo_music(prompt="p", allow_probe_only=True))
    await gufo.started.wait()
    await svc.interrupt()
    assert memory.running and memory.unloads == 0
    with pytest.raises(ImageGenInterrupted):
        await render
    assert memory.unloads == 1


class _FailingMemory(_Memory):
    def __init__(self) -> None:
        super().__init__(running=True)
        self.fail = True
        self.calls = 0

    async def unload_if_running(self) -> bool:
        self.calls += 1
        if self.fail:
            raise GufoMusicMemoryError("YuE2's unload failed: refused")
        return await super().unload_if_running()


async def test_an_image_reclaims_a_yue2_a_failed_unload_left_up(tmp_path: Path) -> None:
    memory = _FailingMemory()
    gufo = _LoadingGufo(memory)
    svc, _, _, _ = _service(tmp_path, gufo=gufo, memory=memory, keep_s=0.0)
    await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert memory.running

    memory.fail = False
    await svc.render_generate(prompt="a fox", aspect="square", resolution="tiny")
    assert memory.unloads == 1 and not memory.running


async def test_a_box_that_never_sings_asks_llama_swap_once(tmp_path: Path) -> None:
    memory = _FailingMemory()
    memory.fail = False
    memory.running = False
    svc, _, _, _ = _service(tmp_path, memory=memory, keep_s=0.0)
    for _ in range(3):
        await svc.render_generate(prompt="a fox", aspect="square", resolution="tiny")
    assert memory.calls == 1


async def test_settings_free_returns_within_its_wait_when_a_render_holds_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(render_module, "SETTINGS_FREE_WAIT_S", 0.05)
    monkeypatch.setattr(render_module, "_SETTINGS_FREE_FLOOR_S", 0.05)
    memory = _Memory()
    gufo = _Blocking(memory)
    # A song that ignores its stop: the free must still return.
    gufo.stop = lambda: None  # type: ignore[method-assign]
    svc, _, _, _ = _service(tmp_path, gufo=gufo, memory=memory, keep_s=300.0)
    render = asyncio.create_task(svc.render_gufo_music(prompt="p", allow_probe_only=True))
    await gufo.started.wait()

    await asyncio.wait_for(svc.free_for_settings(), 2.0)

    assert not render.done()
    gufo._stop.set()  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ImageGenInterrupted):
        await render
    for _ in range(20):
        await asyncio.sleep(0)
    assert not memory.running


class _Restarting(_Blocking):
    """A poll in flight as the watchdog unloads: llama-swap answers it by starting YuE2 again."""

    def stop(self) -> None:
        super().stop()
        self.restart = True

    async def generate(
        self, spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult:
        self.restart = False
        try:
            return await super().generate(spec, on_progress)
        finally:
            if self.restart:
                self.memory.running = True


async def test_a_yue2_restarted_after_the_floor_stop_is_unloaded_by_the_settle(
    tmp_path: Path,
) -> None:
    memory = _Memory()
    gufo = _Restarting(memory)
    yue2 = catalog.get(YUE2)
    assert yue2 is not None
    room = _FLOOR_GB + yue2.coload_gb + yue2.coload_gb_per_min * 6 + 1
    readings = _free(room, room, _FLOOR_GB - 1)

    def read() -> tuple[float, float] | None:
        # The floor only once the song is running: on a loaded runner the watchdog's ticks
        # could otherwise breach before generate began, and a stop before the song starts
        # has no poll in flight to restart YuE2.
        return readings() if gufo.started.is_set() else (_TOTAL_GB, _TOTAL_GB - room)

    svc, _, _, _ = _service(tmp_path, gufo=gufo, memory=memory, read_memory=read)
    with pytest.raises(NoRoomError):
        await svc.render_gufo_music(prompt="p", allow_probe_only=True)
    assert not memory.running and memory.unloads == 2


def _request(svc: ImageRenderService) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(image_render=svc)), state=SimpleNamespace()
    )


async def test_the_probe_is_the_one_way_to_render_yue2_and_reports_the_song(
    tmp_path: Path,
) -> None:
    svc, _, gufo, _ = _service(tmp_path)
    body = debug_image.MusicProbeRequest(
        model=YUE2, prompt="warm piano pop", lyrics="[Verse]\nla", seed=5, include_audio=True
    )
    out = await debug_image.music_probe(body, _request(svc), PRINCIPAL)

    assert gufo.last is not None and gufo.last.max_duration_s is None
    assert (out.model, out.duration_s, out.seed, out.finish) == (YUE2, 42.0, 5, "complete")
    # From the score's header, not the request: what the song was written in.
    assert (out.bpm, out.keyscale, out.score_metre) == (88, "D minor", "4")
    assert out.score == gufo.score and out.phase_seconds and out.audio_base64
    yue2 = catalog.get(YUE2)
    assert yue2 is not None
    assert out.need_gb == round(yue2.coload_gb + yue2.coload_gb_per_min * 6, 1)


async def test_the_probe_passes_a_length_and_a_score_through(tmp_path: Path) -> None:
    svc, _, gufo, _ = _service(tmp_path)
    body = debug_image.MusicProbeRequest(model=YUE2, duration_s=90, score="X:1\nK:C\nCDEF|\n")
    await debug_image.music_probe(body, _request(svc), PRINCIPAL)
    assert gufo.last is not None
    assert gufo.last.max_duration_s == 90.0 and gufo.last.score.startswith("X:1")


async def test_the_probe_maps_yue2s_refusals(tmp_path: Path) -> None:
    svc, _, gufo, _ = _service(tmp_path)
    bad = debug_image.MusicProbeRequest(model=YUE2, language="ja")
    with pytest.raises(HTTPException) as exc:
        await debug_image.music_probe(bad, _request(svc), PRINCIPAL)
    assert exc.value.status_code == 400
    gufo.fail = ImageGenError("out of memory")
    with pytest.raises(HTTPException) as exc:
        await debug_image.music_probe(
            debug_image.MusicProbeRequest(model=YUE2), _request(svc), PRINCIPAL
        )
    assert exc.value.status_code == 502


async def test_the_music_api_still_refuses_yue2(tmp_path: Path) -> None:
    """Until Y2 nothing but the probe renders it: the ACE path never takes its id."""
    svc, _, gufo, _ = _service(tmp_path)
    with pytest.raises(RenderValidationError):
        await svc.render_music(prompt="p", duration_s=30.0, model=YUE2)
    assert gufo.calls == 0


async def test_an_ace_probe_with_no_length_still_renders_30_s(tmp_path: Path) -> None:
    _provision(tmp_path, "ace-step-1.5-turbo")
    svc, _, _, _ = _service(tmp_path)
    out = await debug_image.music_probe(debug_image.MusicProbeRequest(), _request(svc), PRINCIPAL)
    assert out.model != YUE2 and out.duration_s == 30.0 and out.finish is None


class _Scoped:
    def __init__(self, _maker: object, _ctx: object) -> None: ...

    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *exc: object) -> None:
        return None


class _MusicRows:
    def __init__(self) -> None:
        self.inserted: dict[str, Any] | None = None

    async def insert(self, session: object, **kw: Any) -> GeneratedMusic:
        self.inserted = dict(kw)
        window = kw.pop("window", None)
        kw["id"] = kw.pop("row_id", None) or uuid.uuid4()
        return GeneratedMusic(
            **kw,
            window_start_s=window[0] if window else None,
            window_end_s=window[1] if window else None,
        )


class _Blobs:
    def __init__(self) -> None:
        self.puts: list[bytes] = []

    async def put(self, data: bytes) -> str:
        self.puts.append(data)
        return "sha"


def _storing(
    root: Path, monkeypatch: pytest.MonkeyPatch, gufo: FakeGufoMusic
) -> tuple[ImageRenderService, _MusicRows, _Blobs]:
    monkeypatch.setattr(render_module, "scoped_session", _Scoped)
    svc, _, _, _ = _service(root, gufo=gufo)
    rows, blobs = _MusicRows(), _Blobs()
    svc._music_repo = rows  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage]
    svc._blob_store = blobs  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage]
    return svc, rows, blobs


def _offered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Y1 lifts `probe_only`; until then a stored YuE2 song is only reachable this way."""
    yue2 = catalog.get(YUE2)
    assert yue2 is not None
    monkeypatch.setitem(catalog._BY_ID, YUE2, dataclasses.replace(yue2, probe_only=False))  # pyright: ignore[reportPrivateUsage]


_OWNER_CTX = SessionContext(principal_id="owner", principal_kind="owner")


SONG_ROW = uuid.UUID("0a1b2c3d-0000-4000-8000-0000000000aa")


async def test_a_stored_song_keeps_what_its_score_says_and_its_own_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offered(monkeypatch)
    gufo = FakeGufoMusic(finish="truncated")
    svc, rows, blobs = _storing(tmp_path, monkeypatch, gufo)
    await svc.music(
        _OWNER_CTX,
        prompt=" warm piano pop ",
        duration_s=None,
        bpm=120,
        keyscale="C major",
        lyrics="[Verse]\nla",
        language="zh",
        model=YUE2,
        seed=9,
        in_library=False,
        title="Tea",
        row_id=SONG_ROW,
    )
    row = rows.inserted
    assert row is not None and blobs.puts == [FAKE_MP3]
    # A chat render's song lands under the id its card already names.
    assert row["row_id"] == SONG_ROW
    assert gufo.last is not None and gufo.last.max_duration_s is None
    # The score's header wins over the request: it is what the song was written in.
    assert (row["bpm"], row["keyscale"], row["timesignature"]) == (88, "D minor", "4")
    assert (row["prompt"], row["model"], row["duration_s"], row["language"]) == (
        "warm piano pop",
        YUE2,
        42.0,
        "zh",
    )
    assert (row["finish"], row["score_abc"], row["seed"]) == ("truncated", gufo.score, 9)
    assert (row["in_library"], row["title"]) == (False, "Tea")


async def test_a_song_with_no_score_header_falls_back_to_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offered(monkeypatch)
    gufo = FakeGufoMusic(score="X:1\nV:1\nCDEF|\n")
    svc, rows, _ = _storing(tmp_path, monkeypatch, gufo)
    await svc.music(
        _OWNER_CTX, prompt="p", duration_s=60.0, bpm=120, model=YUE2, agent_session_id="child-1"
    )
    assert rows.inserted is not None
    assert (rows.inserted["bpm"], rows.inserted["keyscale"]) == (120, "D minor")
    # A builder's song is its crew's, the same as an ACE-Step track (BUILDER_AGENTS_PLAN B4a).
    assert rows.inserted["agent_session_id"] == "child-1"


@pytest.mark.usefixtures("yue2_probe_only")
async def test_the_music_path_refuses_a_probe_only_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gufo = FakeGufoMusic()
    svc, rows, _ = _storing(tmp_path, monkeypatch, gufo)
    with pytest.raises(RenderValidationError, match="isn't offered yet"):
        await svc.music(_OWNER_CTX, prompt="p", duration_s=None, model=YUE2)
    assert gufo.calls == 0 and rows.inserted is None


async def test_a_song_renders_from_an_edited_score_linked_to_its_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    _offered(monkeypatch)
    gufo = FakeGufoMusic()
    svc, rows, _ = _storing(tmp_path, monkeypatch, gufo)
    source = uuid.uuid4()
    await svc.music(
        _OWNER_CTX,
        prompt="warm piano pop, no drums",
        duration_s=None,
        model=YUE2,
        score="  X:1\nK:Dm\nD2 F2|\n ",
        source_id=source,
    )
    assert gufo.last is not None and gufo.last.score == "X:1\nK:Dm\nD2 F2|"
    assert rows.inserted is not None and rows.inserted["source_id"] == source


@pytest.mark.parametrize(
    ("args", "words"),
    [
        ({"score": "X:1\n"}, "Only YuE2 renders from a score"),
        ({"model": YUE2, "score": "  "}, "The score is empty"),
        ({"model": YUE2, "window": (30.0, 50.0)}, "of a stored song takes a window"),
        ({"model": YUE2, "extend_from": 30.0}, "Only a stored YuE2 song"),
        (
            {"model": YUE2, "window": (1.0, 5.0), "extend_from": 30.0},
            "not both",
        ),
    ],
)
async def test_what_a_score_render_cant_take_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: dict[str, Any], words: str
) -> None:
    _offered(monkeypatch)
    gufo = FakeGufoMusic()
    svc, rows, _ = _storing(tmp_path, monkeypatch, gufo)
    with pytest.raises(RenderValidationError, match=words):
        await svc.music(_OWNER_CTX, prompt="p", duration_s=None, **args)
    assert gufo.calls == 0 and rows.inserted is None


async def test_a_window_waits_until_yue2s_beat_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    _offered(monkeypatch)
    gufo = FakeGufoMusic()
    svc, _, _ = _storing(tmp_path, monkeypatch, gufo)
    with pytest.raises(RenderValidationError, match="beat is checked"):
        await svc.music(
            _OWNER_CTX,
            prompt="p",
            duration_s=None,
            model=YUE2,
            source_id=uuid.uuid4(),
            window=(30.0, 50.0),
        )
    assert gufo.calls == 0


async def test_a_window_keeps_the_source_and_cuts_the_new_take_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    from jbrain.music import splice

    _offered(monkeypatch)
    monkeypatch.setattr(render_module, "YUE2_BEAT_CHECKED", True)
    gufo = FakeGufoMusic()
    svc, rows, blobs = _storing(tmp_path, monkeypatch, gufo)
    source_id = uuid.uuid4()
    source = SimpleNamespace(
        id=source_id, blob_sha256="src", bpm=120, keyscale="A minor", timesignature="3"
    )

    async def _get(_session: object, music_id: str) -> object:
        return source if music_id == str(source_id) else None

    async def _blob(sha: str) -> bytes:
        return b"ORIGINAL" if sha == "src" else b""

    cuts: list[dict[str, Any]] = []

    def _splice(original: bytes, take: bytes, **kw: Any) -> splice.Spliced:
        cuts.append({"original": original, "take": take, **kw})
        return splice.Spliced(b"SPLICED", 180.0, 30.0, 50.0)

    rows.get = _get  # type: ignore[attr-defined]
    blobs.get = _blob  # type: ignore[attr-defined]
    monkeypatch.setattr(render_module.splice, "splice", _splice)
    await svc.music(
        _OWNER_CTX,
        prompt="p",
        duration_s=None,
        model=YUE2,
        score="X:1\nK:Dm\nD2|",
        source_id=source_id,
        window=(31.0, 49.0),
    )
    assert cuts == [
        {
            "original": b"ORIGINAL",
            "take": FAKE_MP3,
            "bpm": 120,
            "beats_per_bar": 3,
            "start_s": 31.0,
            "end_s": 49.0,
        }
    ]
    row = rows.inserted
    assert row is not None and blobs.puts == [b"SPLICED"]
    # The Versions tab reads the window as cut, on the bar lines.
    assert row["window"] == (30.0, 50.0)
    # The rest of the song is still the source: its grid and key, at its own length.
    assert (row["duration_s"], row["bpm"], row["keyscale"], row["timesignature"]) == (
        180.0,
        120,
        "A minor",
        "3",
    )
    assert row["source_id"] == source_id and row["score_abc"] == gufo.score


async def test_a_longer_song_waits_until_yue2s_beat_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    _offered(monkeypatch)
    gufo = FakeGufoMusic()
    svc, _, _ = _storing(tmp_path, monkeypatch, gufo)
    with pytest.raises(RenderValidationError, match="longer waits until"):
        await svc.music(
            _OWNER_CTX,
            prompt="p",
            duration_s=None,
            model=YUE2,
            source_id=uuid.uuid4(),
            score="X:1\nK:C\nC|",
            extend_from=40.0,
        )
    assert gufo.calls == 0


async def test_a_longer_song_keeps_the_source_up_to_its_old_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    from jbrain.music import splice

    _offered(monkeypatch)
    monkeypatch.setattr(render_module, "YUE2_BEAT_CHECKED", True)
    gufo = FakeGufoMusic()
    svc, rows, blobs = _storing(tmp_path, monkeypatch, gufo)
    source_id = uuid.uuid4()
    source = SimpleNamespace(
        id=source_id, blob_sha256="src", bpm=90, keyscale="E minor", timesignature="6"
    )

    async def _get(_session: object, music_id: str) -> object:
        return source if music_id == str(source_id) else None

    async def _blob(sha: str) -> bytes:
        return b"ORIGINAL" if sha == "src" else b""

    cuts: list[dict[str, Any]] = []

    def _extend(original: bytes, take: bytes, **kw: Any) -> splice.Spliced:
        cuts.append({"original": original, "take": take, **kw})
        return splice.Spliced(b"LONGER", 200.0, 160.0, 200.0)

    rows.get = _get  # type: ignore[attr-defined]
    blobs.get = _blob  # type: ignore[attr-defined]
    monkeypatch.setattr(render_module.splice, "extend", _extend)
    await svc.music(
        _OWNER_CTX,
        prompt="p",
        duration_s=None,
        model=YUE2,
        score="X:1\nK:Em\nE2|",
        source_id=source_id,
        extend_from=160.0,
    )
    assert cuts == [
        {
            "original": b"ORIGINAL",
            "take": FAKE_MP3,
            "bpm": 90,
            "from_s": 160.0,
        }
    ]
    row = rows.inserted
    assert row is not None and blobs.puts == [b"LONGER"]
    assert (row["duration_s"], row["bpm"], row["keyscale"], row["timesignature"]) == (
        200.0,
        90,
        "E minor",
        "6",
    )
    assert row["source_id"] == source_id


async def test_a_sketch_writes_the_score_with_no_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.api import music_render

    _offered(monkeypatch)
    gufo = FakeGufoMusic()
    svc, rows, blobs = _storing(tmp_path, monkeypatch, gufo)
    request: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(image_render=svc)))
    out = await music_render._sketch(  # pyright: ignore[reportPrivateUsage]
        music_render.SketchRequest(prompt="warm piano pop", lyrics="[Verse]\nla", seed=5),
        request,
        None,
    )
    assert gufo.last is not None and gufo.last.plan_only and gufo.last.seed == 5
    assert (out.score, out.seed, out.bpm, out.keyscale, out.timesignature) == (
        gufo.score,
        5,
        88,
        "D minor",
        "4",
    )
    # Nothing is stored: the owner renders it, or drops it.
    assert rows.inserted is None and blobs.puts == []


@pytest.mark.usefixtures("yue2_probe_only")
async def test_a_sketch_waits_until_yue2_is_offered(tmp_path: Path) -> None:
    svc, _, gufo, _ = _service(tmp_path)
    with pytest.raises(RenderValidationError, match="isn't offered yet"):
        await svc.render_gufo_music(prompt="p", model=YUE2, plan_only=True)
    assert gufo.calls == 0
