"""YuE2 in the render core (docs/plans/YUE2_MUSIC_PLAN.md §3, Y0): its spec, and the backend
switch, under which a ComfyUI model and a YuE2 process are each freed, interrupted and released
through their own backend."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from jbrain.image_gen import catalog
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted, OnProgress
from jbrain.image_gen.fake import FakeGufoMusic, FakeImageGen
from jbrain.image_gen.gufo_music import GufoMusicResult, GufoMusicSpec
from jbrain.image_gen.render import (
    GEN_MODEL,
    ImageRenderService,
    NoRoomError,
    RenderValidationError,
)
from jbrain.image_gen.weights import REVISION_MARKER
from tests.unit.fakes import FakeComfyUiGateway

YUE2 = "yue2-3b"
_TOTAL_GB = 121.0
_FLOOR_GB = 6.0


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
