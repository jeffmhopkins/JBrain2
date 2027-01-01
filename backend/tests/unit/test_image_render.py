"""The shared `ImageRenderService` directly: dims/seed resolution, the installed gate, the
co-load budget (admit, watch, release), and the typed error mapping — with `FakeImageGen`, an
in-memory blob store and a scripted memory reading, no Postgres. The owner API's behavior
against real PG is in tests/integration/test_images_render_pg.py."""

import asyncio
import contextlib
import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path

import pytest

from jbrain import model_calls
from jbrain.db.session import SessionContext
from jbrain.image_gen import catalog, stage
from jbrain.image_gen.comfyui import (
    EditSpec,
    GenSpec,
    ImageGenError,
    ImageGenInterrupted,
    OnProgress,
)
from jbrain.image_gen.fake import FakeImageGen
from jbrain.image_gen.render import (
    _WARM_MIN_GB,
    EDIT_HD_MODEL,
    EDIT_MODEL,
    GEN_HD_MODEL,
    GEN_MODEL,
    GUFO_RENDER_PAUSED,
    GUFO_STILL_LOADED,
    BesideGufoWindow,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderBusyError,
    RenderValidationError,
    gufo_ledger_room,
    gufo_render_pause,
)
from jbrain.llm import engine as engine_mod
from jbrain.llm import local_catalog
from jbrain.llm.admission import Phase, Pool, Reservation
from jbrain.models.images import GeneratedImage
from tests.unit.fakes import FakeComfyUiGateway

_OWNER = SessionContext(principal_id="owner-1", principal_kind="owner")
_TOTAL_GB = 121.0
_FLOOR_GB = 6.0
_COLOAD_GB = catalog.get(GEN_MODEL).coload_gb  # type: ignore[union-attr]


class MemBlobStore:
    """In-memory content-addressed blob store (the render service only put()s)."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        self.blobs[digest] = data
        return digest


class _FakeRepo:
    """Records the inserted row without a DB (scoped_session is patched to a noop below)."""

    def __init__(self) -> None:
        self.inserted: dict | None = None

    async def insert(self, session: object, **kw: object) -> GeneratedImage:
        self.inserted = dict(kw)
        return GeneratedImage(**kw)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _patch_scoped_session(monkeypatch: pytest.MonkeyPatch) -> None:
    import jbrain.image_gen.render as render_mod

    class _Scoped:
        def __init__(self, _maker: object, _ctx: object) -> None: ...

        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(render_mod, "scoped_session", _Scoped)


@pytest.fixture
def drops(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every page-cache drop the service asks for, without touching a real filesystem cache."""
    seen: list[str] = []

    def _drop(models_dir: str) -> float:
        seen.append(models_dir)
        return 0.5

    monkeypatch.setattr("jbrain.llm.local_weights.drop_image_model_page_cache", _drop)
    return seen


def _provision(root: Path, model_id: str = GEN_MODEL) -> str:
    for f in catalog.get(model_id).files:  # type: ignore[union-attr]
        (root / f.dest_subdir).mkdir(parents=True, exist_ok=True)
        (root / f.dest_subdir / Path(f.repo_path).name).write_bytes(b"w")
    return str(root)


def _free(*free_gb: float) -> Callable[[], tuple[float, float] | None]:
    """A memory reader yielding these free figures in turn, then repeating the last."""
    values = list(free_gb)

    def read() -> tuple[float, float]:
        free = values.pop(0) if len(values) > 1 else values[0]
        return _TOTAL_GB, _TOTAL_GB - free

    return read


async def _tick(_: float) -> None:
    await asyncio.sleep(0)


def _service(
    imagegen: object,
    models_dir: str,
    *,
    read_memory: Callable[[], tuple[float, float] | None] | None = None,
    idle_unload_s: float = 0.0,
    keep_warm_loader: Callable[[], Awaitable[float]] | None = None,
    ledger_room: Callable[[], Awaitable[float | None]] | None = None,
    render_pause: Callable[[], Awaitable[str | None]] | None = None,
    sleep: Callable[[float], Awaitable[None]] = _tick,
    comfyui_process: object | None = None,
) -> tuple[ImageRenderService, _FakeRepo, MemBlobStore, FakeComfyUiGateway]:
    repo, blobs, gateway = _FakeRepo(), MemBlobStore(), FakeComfyUiGateway()
    svc = ImageRenderService(
        imagegen,  # type: ignore[arg-type]
        blobs,  # type: ignore[arg-type]
        repo,  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]  # maker — unused once scoped_session is patched
        gateway,
        models_dir,
        read_memory=read_memory or _free(60.0),
        floor_gb=_FLOOR_GB,
        idle_unload_s=idle_unload_s,
        keep_warm_loader=keep_warm_loader,
        ledger_room=ledger_room,
        render_pause=render_pause,
        sleep=sleep,
        comfyui_process=comfyui_process,  # type: ignore[arg-type]
    )
    return svc, repo, blobs, gateway


async def test_generate_resolves_dims_seed_and_stores(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    svc, repo, blobs, _ = _service(fake, _provision(tmp_path))

    row = await svc.generate(
        _OWNER, prompt="a fox", aspect="portrait", resolution="medium", seed=99
    )

    assert (row.width, row.height) == (768, 1024)  # portrait preset
    assert row.kind == "generate" and row.model == GEN_MODEL
    assert row.seed == 99 and row.steps == 4  # the distilled schedule, not a knob
    assert fake.last_gen is not None and fake.last_gen.seed == 99 and fake.last_gen.steps == 4
    assert repo.inserted is not None and repo.inserted["blob_sha256"] in blobs.blobs


async def test_a_render_is_stamped_with_the_agent_session_that_asked(
    tmp_path: Path, drops: list[str]
) -> None:
    """A builder's picture is its crew's (BUILDER_AGENTS_PLAN B4a): the row carries the
    child's session, which the crew's shelf reads by; a call with none stamps none."""
    svc, repo, _, _ = _service(FakeImageGen(), _provision(tmp_path))
    await svc.generate(
        _OWNER, prompt="x", aspect="square", resolution="medium", agent_session_id="child-1"
    )
    assert repo.inserted is not None and repo.inserted["agent_session_id"] == "child-1"
    await svc.edit(
        _OWNER,
        prompt="y",
        source_bytes=b"src",
        source_sha="abc",
        resolution="medium",
        agent_session_id="child-2",
    )
    assert repo.inserted["agent_session_id"] == "child-2"
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert repo.inserted["agent_session_id"] is None


async def test_generate_random_seed_is_recorded(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path))
    row = await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert isinstance(row.seed, int)
    assert fake.last_gen is not None and fake.last_gen.seed == row.seed


async def test_generate_bad_aspect_or_resolution_raises_validation(
    tmp_path: Path, drops: list[str]
) -> None:
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path))
    with pytest.raises(RenderValidationError, match="aspect"):
        await svc.generate(_OWNER, prompt="x", aspect="hexagon", resolution="medium")
    with pytest.raises(RenderValidationError, match="resolution"):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="gigantic")


@pytest.mark.parametrize("seed", [-1, 2**63])
async def test_a_seed_outside_the_bigint_column_is_refused_before_rendering(
    tmp_path: Path, drops: list[str], seed: int
) -> None:
    """The row's seed is a signed BIGINT: a wilder seed would render, then fail the insert."""
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path))
    with pytest.raises(RenderValidationError, match="seed"):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny", seed=seed)
    assert fake.last_gen is None


async def test_a_model_without_its_weights_is_not_installed(tmp_path: Path) -> None:
    """The gate reads the disk: no files, no render — and the message names the PWA fix,
    never a shell command."""
    fake = FakeImageGen()
    svc, _, _, gateway = _service(fake, str(tmp_path))
    assert not svc.installed(GEN_MODEL)
    with pytest.raises(ModelNotInstalledError, match="Ops → Update"):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is None and gateway.frees == []


def test_an_opt_in_model_without_its_weights_points_at_settings(tmp_path: Path) -> None:
    """Update never fetches an opt-in model, so its message names Settings' Download."""
    svc, _, _, _ = _service(FakeImageGen(), str(tmp_path))
    with pytest.raises(ModelNotInstalledError, match="Download it in Settings") as err:
        svc._require("yue2-3b")
    assert "Ops → Update" not in str(err.value)


def _off(*ids: str) -> Callable[[], Awaitable[frozenset[str]]]:
    async def load() -> frozenset[str]:
        return frozenset(ids)

    return load


async def test_a_switched_off_klein_gives_way_to_the_other(tmp_path: Path) -> None:
    """Covers, the RPG and avatars name no model or the 4B, and have no picker: the owner
    switched a model off, not pictures (owner, 2026-12-22)."""
    _provision(tmp_path, GEN_MODEL)
    models = _provision(tmp_path, GEN_HD_MODEL)
    svc, _, _, _ = _service(FakeImageGen(), models)
    svc._models_off_loader = _off(GEN_MODEL)
    assert (await svc.image_model("generate", None)).id == GEN_HD_MODEL
    assert (await svc.image_model("generate", GEN_MODEL)).id == GEN_HD_MODEL
    assert (await svc.image_model("generate", GEN_HD_MODEL)).id == GEN_HD_MODEL


async def test_a_blank_ask_skips_a_klein_that_is_not_on_the_box(tmp_path: Path) -> None:
    """A removed 4B leaves the HD to draw with; an HD asked by name is still refused, so it
    never quietly renders standard."""
    models = _provision(tmp_path, GEN_HD_MODEL)
    svc, _, _, _ = _service(FakeImageGen(), models)
    assert (await svc.image_model("generate", None)).id == GEN_HD_MODEL
    gen_only = _provision(tmp_path / "other", GEN_MODEL)
    svc, _, _, _ = _service(FakeImageGen(), gen_only)
    with pytest.raises(ModelNotInstalledError):
        await svc.image_model("generate", GEN_HD_MODEL)


async def test_every_klein_of_a_kind_off_is_refused_by_name(tmp_path: Path) -> None:
    models = _provision(tmp_path, GEN_MODEL)
    svc, _, _, _ = _service(FakeImageGen(), models)
    svc._models_off_loader = _off(GEN_MODEL, GEN_HD_MODEL)
    with pytest.raises(RenderValidationError, match="switched off in Settings"):
        await svc.image_model("generate", None)
    with pytest.raises(RenderValidationError, match="isn't an image edit model"):
        await svc.image_model("edit", GEN_MODEL)


async def test_resolved_names_the_model_a_render_would_use(tmp_path: Path) -> None:
    """The sync twin the painters ask before warming: the off set as last read."""
    _provision(tmp_path, GEN_MODEL)
    models = _provision(tmp_path, GEN_HD_MODEL)
    svc, _, _, _ = _service(FakeImageGen(), models)
    assert svc.resolved("generate") == GEN_MODEL
    svc._models_off_loader = _off(GEN_MODEL)
    await svc.models_off()
    assert svc.resolved("generate") == GEN_HD_MODEL
    assert svc.resolved("generate", GEN_MODEL) == GEN_HD_MODEL
    # Edit reads generate's files, and only the 4B's generate is off: its edit stays on.
    assert svc.resolved("edit") == EDIT_MODEL
    svc._models_off_loader = _off(GEN_MODEL, GEN_HD_MODEL)
    await svc.models_off()
    assert svc.resolved("generate") is None


def test_a_recommended_model_the_owner_removed_points_at_settings(tmp_path: Path) -> None:
    """Update leaves a removed model out, so Ops → Update is no longer the way back."""
    (tmp_path / ".owner-removed").write_text(f'["{GEN_MODEL}"]')
    svc, _, _, _ = _service(FakeImageGen(), str(tmp_path))
    with pytest.raises(ModelNotInstalledError, match="Download it in Settings") as err:
        svc._require(GEN_MODEL)
    assert "Ops → Update" not in str(err.value)


async def test_the_render_never_unloads_the_llm(tmp_path: Path, drops: list[str]) -> None:
    """The owner's rule: the service has no handle on the LLM gateway at all, so a render
    can only fit beside the model or be refused."""
    import inspect

    params = inspect.signature(ImageRenderService.__init__).parameters
    assert not any("local" in name or "evict" in name for name in params)


async def test_a_render_that_fits_runs_and_puts_the_box_back(
    tmp_path: Path, drops: list[str]
) -> None:
    """Room above the floor covers `coload_gb`: it renders, then ComfyUI's models are freed
    and the weights' page cache dropped, so the box ends where it began."""
    fake = FakeImageGen()
    models = _provision(tmp_path)
    svc, _, _, gateway = _service(fake, models, read_memory=_free(_FLOOR_GB + _COLOAD_GB + 0.5))
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is not None
    assert gateway.frees == [(True, True)]
    assert drops and set(drops) == {models}


async def test_a_render_that_does_not_fit_is_refused_with_the_numbers(
    tmp_path: Path, drops: list[str]
) -> None:
    """Too little room: nothing is loaded, and the refusal says how much there was and how much
    it needed. A stale page-cache copy is dropped, then ComfyUI freed, and re-read first."""
    fake = FakeImageGen()
    svc, _, _, gateway = _service(fake, _provision(tmp_path), read_memory=_free(20.0))
    with pytest.raises(NoRoomError) as exc:
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    message = str(exc.value)
    assert "14.0 GB free above the 6 GB floor" in message
    # Named, so the tool can say what would need less (a smaller model, never a smaller size).
    assert exc.value.model_id == "flux2-klein-4b"
    assert (
        f"about {_COLOAD_GB:.0f} GB" in message and "The language model was not touched" in message
    )
    assert fake.last_gen is None
    # Relief: the stale page-cache copy, then whatever ComfyUI held. Never the language model.
    assert gateway.frees == [(True, True)] and len(drops) == 2


async def test_memory_comfyui_holds_untracked_is_freed_before_a_refusal(
    tmp_path: Path, drops: list[str]
) -> None:
    """ComfyUI held 8 GB beside Gufo with no warm model on record, and a picture was refused
    (2026-12-19): freeing it is what makes the room."""
    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 2
    svc, _, _, gateway = _service(fake, _provision(tmp_path), read_memory=_free(27.7, 27.7, roomy))
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert gateway.frees[0] == (True, True) and fake.last_gen is not None


class _FakeComfyUiProcess:
    """ComfyUI's container: what it holds after each free, and the restarts asked of it. As a
    memory reader it gives the box back what the restart freed, so a test that the room comes
    from the restart fails if the restart never happens."""

    def __init__(
        self, held: float | None, *, fail_read: bool = False, base_free: float = 0.0
    ) -> None:
        self.held = held
        self.fail_read = fail_read
        self.base_free = base_free
        self.restarts = 0
        self.finished = 0
        self.gate: asyncio.Event | None = None

    async def held_gb(self) -> float | None:
        if self.fail_read:
            raise RuntimeError("supervisor down")
        return self.held

    async def restart(self) -> bool:
        self.restarts += 1
        if self.gate is not None:
            await self.gate.wait()
        self.held = 0.7
        self.finished += 1
        return True

    def read(self) -> tuple[float, float]:
        free = self.base_free + (8.8 - (self.held or 0.0))
        return _TOTAL_GB, _TOTAL_GB - free


async def _drain() -> None:
    """Long enough for background work to run: the page-cache drop goes through a real thread,
    so counting event-loop ticks alone is not enough on a loaded runner."""
    for _ in range(10):
        await asyncio.sleep(0.01)


async def test_a_comfyui_still_holding_after_its_free_is_restarted_and_the_render_runs(
    tmp_path: Path, drops: list[str]
) -> None:
    """2026-12-21: a picture refused 0.6 GB short beside Gufo, ComfyUI holding 8.8 GB with
    nothing loaded after its free. The restart is what makes the room."""
    fake = FakeImageGen()
    process = _FakeComfyUiProcess(8.8, base_free=_FLOOR_GB + _COLOAD_GB - 0.6)
    svc, _, _, gateway = _service(
        fake, _provision(tmp_path), read_memory=process.read, comfyui_process=process
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert gateway.frees[0] == (True, True)
    assert process.finished == 1 and fake.last_gen is not None


async def test_without_the_restart_the_same_box_is_refused(
    tmp_path: Path, drops: list[str]
) -> None:
    process = _FakeComfyUiProcess(8.8, base_free=_FLOOR_GB + _COLOAD_GB - 0.6)
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path), read_memory=process.read)
    with pytest.raises(NoRoomError):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")


async def test_a_render_that_releases_at_once_restarts_comfyui_after_answering(
    tmp_path: Path, drops: list[str]
) -> None:
    """Keep-warm 0 (and a failed render) release in the settle: the restart must not hold up
    the answer, so it runs behind the lock once the render has let go."""
    process = _FakeComfyUiProcess(8.8)
    process.gate = asyncio.Event()
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path), comfyui_process=process)
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is not None and process.finished == 0, "answered before any restart"
    await _drain()
    assert process.restarts == 1
    process.gate.set()
    await _drain()
    assert process.finished == 1


async def test_a_comfyui_that_let_go_on_its_free_is_not_restarted(
    tmp_path: Path, drops: list[str]
) -> None:
    process = _FakeComfyUiProcess(0.7)
    svc, _, _, gateway = _service(FakeImageGen(), _provision(tmp_path), comfyui_process=process)
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    await _drain()
    assert gateway.frees == [(True, True)] and process.restarts == 0


@pytest.mark.parametrize("fail_read", [False, True])
async def test_an_unknown_hold_never_restarts_comfyui(
    tmp_path: Path, drops: list[str], fail_read: bool
) -> None:
    """No container (ComfyUI stopped) or no reading: a restart would start a stopped ComfyUI
    or bounce one on a guess, so it is left as it is and the render still goes ahead."""
    process = _FakeComfyUiProcess(8.8 if fail_read else None, fail_read=fail_read)
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path), comfyui_process=process)
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    await _drain()
    assert process.restarts == 0 and fake.last_gen is not None


async def test_a_failed_free_skips_the_restart_check(tmp_path: Path, drops: list[str]) -> None:
    """ComfyUI that refused its free is stopped or gone: nothing to read, nothing to bounce."""
    process = _FakeComfyUiProcess(8.8)
    svc, _, _, gateway = _service(FakeImageGen(), _provision(tmp_path), comfyui_process=process)
    gateway.fail_free = True
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    await _drain()
    assert process.restarts == 0


async def test_a_failed_restart_is_logged_not_fatal(tmp_path: Path, drops: list[str]) -> None:
    class _Broken(_FakeComfyUiProcess):
        async def restart(self) -> bool:
            self.restarts += 1
            raise RuntimeError("docker said no")

    process = _Broken(8.8)
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path), comfyui_process=process)
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    await _drain()
    assert process.restarts == 1 and fake.last_gen is not None


async def test_the_settings_free_restarts_a_held_comfyui_with_nothing_warm(
    tmp_path: Path, drops: list[str]
) -> None:
    """After an api restart nothing is on record as warm, yet ComfyUI can still hold 8 GB:
    Settings "free memory" is the owner's lever for exactly that state."""
    process = _FakeComfyUiProcess(8.8)
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path), comfyui_process=process)
    svc.restart_held_in_background()
    await _drain()
    assert process.finished == 1


async def test_a_background_check_leaves_a_model_warmed_ahead_of_it(
    tmp_path: Path, drops: list[str]
) -> None:
    """A render queued ahead of the check may leave its weights warm, and that hold is wanted."""
    process = _FakeComfyUiProcess(8.8)
    svc, _, _, _ = _service(
        FakeImageGen(),
        _provision(tmp_path),
        keep_warm_loader=_keep([-1.0]),
        comfyui_process=process,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    svc.restart_held_in_background()
    await _drain()
    assert process.restarts == 0


async def test_a_warm_song_does_not_keep_comfyuis_hold(tmp_path: Path, drops: list[str]) -> None:
    """A warm YuE2 lives in llama-swap: ComfyUI's 8.8 GB beside it is pure waste, and the next
    song (warm, so admission's own fallback is skipped) would be refused for it."""
    process = _FakeComfyUiProcess(8.8)
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path), comfyui_process=process)
    svc._warm = catalog.get("yue2-3b")
    svc.restart_held_in_background()
    await _drain()
    assert process.finished == 1


async def test_relief_that_makes_room_lets_the_render_run(tmp_path: Path, drops: list[str]) -> None:
    """The first reading is short only because of an earlier render's page-cache residue;
    once dropped, the second reading fits and the render goes ahead."""
    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 5
    svc, _, _, _ = _service(fake, _provision(tmp_path), read_memory=_free(20.0, roomy))
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is not None


async def test_an_unreadable_memory_reading_refuses(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path), read_memory=lambda: None)
    with pytest.raises(NoRoomError, match="Can't read") as exc:
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert exc.value.model_id is None
    assert fake.last_gen is None


def _room(gb: float | None) -> Callable[[], Awaitable[float | None]]:
    async def read() -> float | None:
        return gb

    return read


async def test_memory_the_ledger_promised_away_refuses_a_render_that_looks_like_it_fits(
    tmp_path: Path, drops: list[str]
) -> None:
    """Gufo backs its pool as conversations grow, so promised memory reads as free: the render
    must clear the ledger's room too, or it takes pages the engine is about to need."""
    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 20
    svc, _, _, gateway = _service(
        fake, _provision(tmp_path), read_memory=_free(roomy), ledger_room=_room(3.0)
    )
    with pytest.raises(NoRoomError) as exc:
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    message = str(exc.value)
    assert "once its pool fills it leaves 3.0 GB above the 6 GB floor" in message
    assert "The language model was not touched" in message
    assert fake.last_gen is None and gateway.frees == []


async def test_a_ledger_with_room_lets_the_render_run(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 5
    svc, _, _, _ = _service(
        fake, _provision(tmp_path), read_memory=_free(roomy), ledger_room=_room(_COLOAD_GB + 1)
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is not None


async def test_a_ledger_with_no_say_leaves_the_measurement_to_decide(
    tmp_path: Path, drops: list[str]
) -> None:
    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 5
    svc, _, _, _ = _service(
        fake, _provision(tmp_path), read_memory=_free(roomy), ledger_room=_room(None)
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is not None


async def test_an_unreadable_ledger_refuses(tmp_path: Path, drops: list[str]) -> None:
    async def broken() -> float | None:
        raise RuntimeError("db down")

    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 5
    svc, _, _, _ = _service(
        fake, _provision(tmp_path), read_memory=_free(roomy), ledger_room=broken
    )
    with pytest.raises(NoRoomError, match="promised"):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is None


class _Engine:
    def __init__(self, value: str) -> None:
        self.value = value

    async def get(self) -> str:
        return self.value


class _Ledger:
    def __init__(self, served: str = "gufo") -> None:
        self.reads = 0
        self.served = served

    async def pools(self) -> tuple[Pool, Pool]:
        self.reads += 1
        return (
            Pool(total_gb=120.0, reserve_gb=_FLOOR_GB, measured_free_gb=90.0),
            Pool(total_gb=108.0, reserve_gb=_FLOOR_GB, measured_free_gb=80.0),
        )

    async def live(self) -> list[Reservation]:
        self.reads += 1
        return [
            Reservation(
                instance_id="g-1",
                served_model=self.served,
                phase=Phase.RESIDENT,
                host_gb=56.0,
                device_gb=40.0,
            )
        ]


async def test_gufo_ledger_room_reads_the_ledger_only_on_gufo() -> None:
    ledger = _Ledger()
    engine = _Engine(engine_mod.GUFO)
    room = gufo_ledger_room(engine, lambda: ledger)
    # Host 120 - 6 - 56 = 58, device 108 - 6 - 40 = 62: the tighter layer binds.
    assert await room() == pytest.approx(58.0)
    engine.value = "flash-next"  # a stale value the reader no longer hands it
    assert await room() is None
    assert ledger.reads == 2  # one pools() and one live(), both on Gufo


async def test_gufo_ledger_room_has_no_say_without_a_ledger() -> None:
    room = gufo_ledger_room(_Engine(engine_mod.GUFO), lambda: None)
    assert await room() is None


async def test_a_pause_refuses_before_anything_is_read_or_loaded(
    tmp_path: Path, drops: list[str]
) -> None:
    async def paused() -> str | None:
        return GUFO_RENDER_PAUSED

    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 20
    svc, _, _, gateway = _service(
        fake, _provision(tmp_path), read_memory=_free(roomy), render_pause=paused
    )
    with pytest.raises(NoRoomError, match="paused while the Gufo engine serves"):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is None and gateway.frees == [] and drops == []


async def test_an_unreadable_pause_refuses(tmp_path: Path, drops: list[str]) -> None:
    async def broken() -> str | None:
        raise RuntimeError("settings down")

    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path), render_pause=broken)
    with pytest.raises(NoRoomError, match="Can't tell whether the language model is loaded"):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is None


async def test_no_pause_lets_the_render_run(tmp_path: Path, drops: list[str]) -> None:
    async def clear() -> str | None:
        return None

    fake = FakeImageGen()
    roomy = _FLOOR_GB + _COLOAD_GB + 5
    svc, _, _, _ = _service(
        fake, _provision(tmp_path), read_memory=_free(roomy), render_pause=clear
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert fake.last_gen is not None


_GUFO = local_catalog.GUFO_QWEN4_ID


async def test_gufo_pause_holds_every_render_that_is_not_lent() -> None:
    """Even with Gufo idle-unloaded: without a lend's hold, a chat could load it mid-render."""
    ledger = _Ledger(served="whisper")
    pause = gufo_render_pause(_Engine(engine_mod.GUFO), lambda: ledger, lambda: False)
    assert await pause() == GUFO_RENDER_PAUSED


async def test_gufo_pause_lifts_inside_a_lend_once_the_model_has_left() -> None:
    ledger = _Ledger(served="whisper")
    pause = gufo_render_pause(_Engine(engine_mod.GUFO), lambda: ledger, lambda: True)
    assert await pause() is None


async def test_gufo_pause_holds_a_lend_whose_unload_did_not_land() -> None:
    """A failed unload leaves the row DRAINING and charged: the model may still be running."""
    ledger = _Ledger(served=_GUFO)
    pause = gufo_render_pause(_Engine(engine_mod.GUFO), lambda: ledger, lambda: True)
    assert await pause() == GUFO_STILL_LOADED
    no_ledger = gufo_render_pause(_Engine(engine_mod.GUFO), lambda: None, lambda: True)
    assert await no_ledger() == GUFO_STILL_LOADED


async def test_gufo_pause_never_touches_the_other_engines() -> None:
    ledger = _Ledger(served=_GUFO)
    for other in ("standard", "flash-next"):
        pause = gufo_render_pause(_Engine(other), lambda: ledger, lambda: False)
        assert await pause() is None
    assert ledger.reads == 0


async def test_an_open_beside_window_lets_a_render_run_beside_a_loaded_gufo() -> None:
    """The watched kernel test: Gufo loaded, no lend, and the render still runs."""
    clock = [0.0]
    window = BesideGufoWindow(clock=lambda: clock[0])
    ledger = _Ledger(served=_GUFO)
    pause = gufo_render_pause(_Engine(engine_mod.GUFO), lambda: ledger, lambda: False, window)
    assert await pause() == GUFO_RENDER_PAUSED
    window.open(10)
    assert await pause() is None
    clock[0] += 10 * 60
    assert await pause() == GUFO_RENDER_PAUSED  # closes on its own
    window.open(5)
    window.close()
    assert await pause() == GUFO_RENDER_PAUSED


async def test_a_fixed_kernel_lifts_the_gufo_pause_and_an_old_one_brings_it_back() -> None:
    """The owner turned renders beside Gufo on full time once 7.3.9 ran them clean."""
    ledger = _Ledger(served=_GUFO)
    fixed = [True]
    pause = gufo_render_pause(
        _Engine(engine_mod.GUFO), lambda: ledger, lambda: False, None, lambda: fixed[0]
    )
    assert await pause() is None
    fixed[0] = False
    assert await pause() == GUFO_RENDER_PAUSED


async def test_a_lent_render_still_waits_out_the_unload_on_a_fixed_kernel() -> None:
    ledger = _Ledger(served=_GUFO)
    pause = gufo_render_pause(
        _Engine(engine_mod.GUFO), lambda: ledger, lambda: True, None, lambda: True
    )
    assert await pause() == GUFO_STILL_LOADED


def test_the_beside_window_is_bounded_to_an_hour() -> None:
    window = BesideGufoWindow()
    for bad in (0, BesideGufoWindow.MAX_MINUTES + 1):
        with pytest.raises(ValueError):
            window.open(bad)
    assert window.remaining_s() == 0


class _SlowGen(FakeImageGen):
    """A render that runs until ComfyUI is interrupted, as a real one does at the floor."""

    def __init__(self, gateway_ref: list[FakeComfyUiGateway]) -> None:
        super().__init__()
        self._gateway_ref = gateway_ref

    async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
        for _ in range(500):
            if self._gateway_ref[0].interrupts:
                raise ImageGenInterrupted("stopped")
            await asyncio.sleep(0.01)
        return await super().generate(spec, on_progress)


async def test_the_watchdog_stops_a_render_that_reaches_the_floor(
    tmp_path: Path, drops: list[str]
) -> None:
    """Admitted with room, then free memory falls under the floor mid-render: ComfyUI is
    interrupted, its models freed, and the caller gets the numbers rather than a bare stop."""
    ref: list[FakeComfyUiGateway] = []
    gen = _SlowGen(ref)
    svc, repo, _, gateway = _service(
        gen, _provision(tmp_path), read_memory=_free(_FLOOR_GB + _COLOAD_GB + 1, 30.0, 4.5)
    )
    ref.append(gateway)
    with pytest.raises(NoRoomError) as exc:
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert gateway.interrupts == 1
    assert "fell to 4.5 GB" in str(exc.value) and "Nothing was saved" in str(exc.value)
    assert exc.value.model_id is None
    assert gateway.frees == [(True, True)]  # released even on the failure path
    assert repo.inserted is None


async def test_the_watchdog_records_what_the_render_cost(tmp_path: Path, drops: list[str]) -> None:
    """The probe's numbers: free before, the lowest point, and the peak between them."""
    ref: list[FakeComfyUiGateway] = []

    class _Measured(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            # Long enough in real time for the watchdog's page-cache drop (a worker thread)
            # and its samples to land.
            await asyncio.sleep(0.3)
            return await super().generate(spec, on_progress)

    start = _FLOOR_GB + _COLOAD_GB + 2
    svc, _, _, gateway = _service(
        _Measured(), _provision(tmp_path), read_memory=_free(start, start - 10, start - 17)
    )
    ref.append(gateway)
    png, spec, stats = await svc.render_generate(prompt="x", aspect="square", resolution="small")
    assert png.startswith(b"\x89PNG") and (spec.width, spec.height) == (768, 768)
    assert stats.free_before_gb == start and stats.min_free_gb == start - 17
    assert stats.peak_gb == 17.0 and stats.samples
    assert stats.page_cache_dropped_gb > 0
    assert gateway.interrupts == 0


async def test_an_interrupt_the_owner_asked_for_is_not_a_memory_refusal(
    tmp_path: Path, drops: list[str]
) -> None:
    class _Stopped(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            raise ImageGenInterrupted("owner stopped it")

    svc, _, _, gateway = _service(_Stopped(), _provision(tmp_path))
    with pytest.raises(ImageGenInterrupted):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert gateway.frees == [(True, True)]


async def test_a_render_error_propagates_and_still_releases(
    tmp_path: Path, drops: list[str]
) -> None:
    class _Broken(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            raise ImageGenError("comfyui exploded")

    svc, repo, _, gateway = _service(_Broken(), _provision(tmp_path))
    with pytest.raises(ImageGenError):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert gateway.frees == [(True, True)] and repo.inserted is None


async def test_a_failed_free_is_logged_not_fatal(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    svc, repo, _, gateway = _service(fake, _provision(tmp_path))
    gateway.fail_free = True
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    assert repo.inserted is not None


async def test_renders_are_serialized(tmp_path: Path, drops: list[str]) -> None:
    """Two renders admitted against the same free memory would each think they had all of it,
    so the second waits for the first to finish and release."""
    running: list[int] = []
    peak: list[int] = []

    class _Counting(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            running.append(1)
            peak.append(len(running))
            await asyncio.sleep(0)
            running.pop()
            return await super().generate(spec, on_progress)

    svc, _, _, _ = _service(_Counting(), _provision(tmp_path))
    await asyncio.gather(
        *(svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium") for _ in range(3))
    )
    assert max(peak) == 1


async def test_edit_records_source_and_real_output_dims(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen(out_dims=(1184, 880))
    svc, repo, _, _ = _service(fake, _provision(tmp_path))
    row = await svc.edit(
        _OWNER,
        prompt="add a hat",
        source_bytes=b"src",
        source_sha="abc",
        resolution="large",
        seed=5,
    )
    assert row.kind == "edit" and row.model == EDIT_MODEL and row.steps == 4
    assert (row.width, row.height) == (1184, 880)  # the PNG's real dims, not a preset
    assert repo.inserted is not None and repo.inserted["source_sha256"] == "abc"
    spec = fake.last_edit
    assert isinstance(spec, EditSpec) and spec.megapixels == 1.6 and spec.seed == 5


async def test_edit_passes_references_primary_first(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path))
    refs: Sequence[bytes] = [b"ref-a", b"ref-b"]
    await svc.edit(
        _OWNER,
        prompt="x",
        source_bytes=b"primary",
        source_sha="s",
        resolution="medium",
        extra_sources=refs,
    )
    assert fake.last_sources == [b"primary", b"ref-a", b"ref-b"]


async def test_edit_bad_resolution_raises_validation(tmp_path: Path, drops: list[str]) -> None:
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path))
    with pytest.raises(RenderValidationError):
        await svc.edit(_OWNER, prompt="x", source_bytes=b"s", source_sha="s", resolution="gigantic")


async def test_edit_is_budgeted_like_generate(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path), read_memory=_free(10.0))
    with pytest.raises(NoRoomError):
        await svc.edit(_OWNER, prompt="x", source_bytes=b"s", source_sha="s", resolution="medium")
    assert fake.last_edit is None


async def test_render_edit_stores_nothing(tmp_path: Path, drops: list[str]) -> None:
    """The RPG portrait keeps its own copy, so the no-store edit must not add a gallery row."""
    fake = FakeImageGen()
    svc, repo, _, _ = _service(fake, _provision(tmp_path))
    png, spec = await svc.render_edit(prompt="add a scar", source_bytes=b"s", resolution="tiny")
    assert png and isinstance(spec, EditSpec) and spec.megapixels == 0.26
    assert repo.inserted is None and fake.last_sources == [b"s"]


class _IdleClock:
    """Watchdog ticks pass at once; the idle-unload wait blocks until the test lets it go."""

    def __init__(self, idle_s: float) -> None:
        self.idle_s = idle_s
        self.expire = asyncio.Event()

    async def sleep(self, seconds: float) -> None:
        if seconds == self.idle_s:
            await self.expire.wait()
        else:
            await asyncio.sleep(0)


async def _settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def test_a_finished_render_stays_warm_then_unloads_when_idle(
    tmp_path: Path, drops: list[str]
) -> None:
    """The owner's rule: not resident between batches, but not reloaded per portrait either.
    The load's page-cache copy goes at once; the weights go when the idle timer runs out."""
    clock = _IdleClock(120.0)
    svc, _, _, gateway = _service(
        FakeImageGen(), _provision(tmp_path), idle_unload_s=120.0, sleep=clock.sleep
    )
    assert not svc.is_warm("flux2-klein-4b")
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    await _settle()
    assert gateway.frees == [] and drops, "warm: weights kept, page cache dropped"
    assert svc.is_warm("flux2-klein-4b") and not svc.is_warm("no-such-model")
    clock.expire.set()
    await _settle()
    assert gateway.frees == [(True, True)]
    assert not svc.is_warm("flux2-klein-4b")


async def test_the_idle_unload_restarts_a_comfyui_that_kept_the_weights(
    tmp_path: Path, drops: list[str]
) -> None:
    """The automatic unload ran at 20:18 on 2026-12-21 and ComfyUI's memory rose to 8.8 GB:
    the timer's own release is where the restart has to happen, not only at the next render."""
    clock = _IdleClock(120.0)
    process = _FakeComfyUiProcess(8.8)
    svc, _, _, gateway = _service(
        FakeImageGen(),
        _provision(tmp_path),
        idle_unload_s=120.0,
        sleep=clock.sleep,
        comfyui_process=process,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    await _drain()
    assert process.restarts == 0, "warm: nothing freed, nothing restarted"
    clock.expire.set()
    await _drain()
    assert gateway.frees == [(True, True)] and process.restarts == 1


async def test_cancelling_the_idle_unload_mid_restart_still_lets_the_restart_finish(
    tmp_path: Path, drops: list[str]
) -> None:
    """`mark_cold` cancels the idle timer, which can land during the restart: the lock must stay
    held until ComfyUI is back, or the next render is admitted against one still starting."""
    clock = _IdleClock(120.0)
    process = _FakeComfyUiProcess(8.8)
    process.gate = asyncio.Event()
    svc, _, _, _ = _service(
        FakeImageGen(),
        _provision(tmp_path),
        idle_unload_s=120.0,
        sleep=clock.sleep,
        comfyui_process=process,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    clock.expire.set()
    await _drain()
    assert process.restarts == 1
    svc.mark_cold()
    await _drain()
    assert svc.busy()
    process.gate.set()
    await _drain()
    assert process.finished == 1 and not svc.busy()


async def test_a_warm_picture_is_not_admitted_on_less_than_one_takes(tmp_path: Path) -> None:
    """klein 4B's allowance sits 5.5 GB over its weights, and its warm renders have peaked just
    under 7 GB: with 6 GB of room one would be stopped at the floor and saved nowhere."""
    svc, gen, _, _ = _service(
        FakeImageGen(),
        _provision(tmp_path),
        read_memory=_free(_FLOOR_GB + _COLOAD_GB + 1, _FLOOR_GB + 6.0),
        idle_unload_s=600,
        sleep=_IdleClock(600).sleep,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    with pytest.raises(NoRoomError, match="needs about 7 GB"):
        await svc.generate(_OWNER, prompt="y", aspect="square", resolution="medium")


async def test_a_warm_model_needs_only_the_room_beyond_its_weights(
    tmp_path: Path, drops: list[str]
) -> None:
    """While klein is still loaded, the next render (generate or edit — same weights) only has
    to add activations and decode, so it is admitted with less free memory than a cold one,
    and it restarts the idle timer instead of unloading."""
    clock = _IdleClock(120.0)
    model = catalog.get(GEN_MODEL)
    assert model is not None
    warm_room = max(model.coload_gb - model.vram_gb, _WARM_MIN_GB) + 0.5
    reads = _free(_FLOOR_GB + _COLOAD_GB + 1, _FLOOR_GB + warm_room)
    svc, _, _, gateway = _service(
        FakeImageGen(),
        _provision(tmp_path),
        read_memory=reads,
        idle_unload_s=120.0,
        sleep=clock.sleep,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    await svc.edit(_OWNER, prompt="y", source_bytes=b"s", source_sha="s", resolution="medium")
    await _settle()
    assert gateway.frees == [], "the warm model was reused, not reloaded"


async def test_a_cold_model_in_the_same_room_is_refused(tmp_path: Path, drops: list[str]) -> None:
    model = catalog.get(GEN_MODEL)
    assert model is not None
    warm_room = max(model.coload_gb - model.vram_gb, _WARM_MIN_GB) + 0.5
    svc, _, _, _ = _service(
        FakeImageGen(), _provision(tmp_path), read_memory=_free(_FLOOR_GB + warm_room)
    )
    with pytest.raises(NoRoomError):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")


async def test_marking_cold_cancels_the_timer_and_budgets_a_full_load(
    tmp_path: Path, drops: list[str]
) -> None:
    """Settings' "free memory" unloads the model behind the service's back; after it, the
    next render must budget for a cold load again."""
    clock = _IdleClock(120.0)
    model = catalog.get(GEN_MODEL)
    assert model is not None
    warm_room = max(model.coload_gb - model.vram_gb, _WARM_MIN_GB) + 0.5
    reads = _free(_FLOOR_GB + _COLOAD_GB + 1, _FLOOR_GB + warm_room)
    svc, _, _, _ = _service(
        FakeImageGen(),
        _provision(tmp_path),
        read_memory=reads,
        idle_unload_s=120.0,
        sleep=clock.sleep,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")
    svc.mark_cold()
    with pytest.raises(NoRoomError):
        await svc.generate(_OWNER, prompt="x", aspect="square", resolution="medium")


def _keep(seconds: list[float]) -> Callable[[], Awaitable[float]]:
    """A keep-warm setting the test can change between renders, like the owner's Settings."""

    async def load() -> float:
        return seconds[0]

    return load


async def test_the_owner_setting_times_the_unload(tmp_path: Path, drops: list[str]) -> None:
    setting = [600.0]
    clock = _IdleClock(600.0)
    svc, _, _, gateway = _service(
        FakeImageGen(), _provision(tmp_path), keep_warm_loader=_keep(setting), sleep=clock.sleep
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    await _settle()
    assert gateway.frees == [], "warm for the owner's 600 s, not the 0 s fallback"
    clock.expire.set()
    await _settle()
    assert gateway.frees == [(True, True)]


async def test_never_keeps_the_model_until_something_frees_it(
    tmp_path: Path, drops: list[str]
) -> None:
    """An RPG session: the owner sets "never", and no timer ever unloads klein."""
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        await asyncio.sleep(0)

    svc, _, _, gateway = _service(
        FakeImageGen(), _provision(tmp_path), keep_warm_loader=_keep([-1.0]), sleep=sleep
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    await _settle()
    assert gateway.frees == [] and svc._idle_task is None
    assert set(sleeps) <= {1.0}, "only watchdog ticks: no idle wait was ever started"


async def test_zero_frees_at_once(tmp_path: Path, drops: list[str]) -> None:
    svc, _, _, gateway = _service(
        FakeImageGen(), _provision(tmp_path), keep_warm_loader=_keep([0.0])
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    assert gateway.frees == [(True, True)]


async def test_an_unreadable_setting_falls_back_and_never_fails_the_render(
    tmp_path: Path, drops: list[str]
) -> None:
    async def broken() -> float:
        raise RuntimeError("db down")

    svc, repo, _, gateway = _service(
        FakeImageGen(), _provision(tmp_path), keep_warm_loader=broken, idle_unload_s=0.0
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    assert repo.inserted and gateway.frees == [(True, True)]


async def test_changing_the_setting_retimes_a_warm_model(tmp_path: Path, drops: list[str]) -> None:
    """Never → 0 frees the model already loaded; never → a timer starts the countdown now."""
    setting = [-1.0]
    clock = _IdleClock(30.0)
    svc, _, _, gateway = _service(
        FakeImageGen(), _provision(tmp_path), keep_warm_loader=_keep(setting), sleep=clock.sleep
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    setting[0] = 30.0
    await svc.apply_keep_warm()
    await _settle()
    assert gateway.frees == []
    clock.expire.set()
    await _settle()
    assert gateway.frees == [(True, True)]

    await svc.apply_keep_warm()  # nothing warm: a no-op
    assert gateway.frees == [(True, True)]
    setting[0] = -1.0
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    setting[0] = 0.0
    await svc.apply_keep_warm()
    assert gateway.frees == [(True, True), (True, True)]


async def test_a_cancelled_render_stops_comfyui_too(tmp_path: Path, drops: list[str]) -> None:
    """A client that goes away cancels the request; its prompt must not keep running in
    ComfyUI under the next render's admission reading."""

    class _Hangs(FakeImageGen):
        async def generate(self, spec: object, on_progress: object = None) -> bytes:  # type: ignore[override]
            await asyncio.Event().wait()
            return b""

    svc, _, _, gateway = _service(_Hangs(), _provision(tmp_path))
    task = asyncio.create_task(svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny"))
    await _settle()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert gateway.interrupts == 1 and gateway.frees == [(True, True)]


async def test_a_keep_warm_change_mid_render_returns_at_once(
    tmp_path: Path, drops: list[str]
) -> None:
    """The render re-reads the setting as it ends, so Settings never waits on the lock."""
    started, release = asyncio.Event(), asyncio.Event()

    class _Slow(FakeImageGen):
        async def generate(self, spec: object, on_progress: object = None) -> bytes:  # type: ignore[override]
            started.set()
            await release.wait()
            return await super().generate(spec, on_progress)  # type: ignore[arg-type]

    svc, _, _, _ = _service(_Slow(), _provision(tmp_path))
    task = asyncio.create_task(svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny"))
    await started.wait()
    await asyncio.wait_for(svc.apply_keep_warm(), timeout=1.0)
    release.set()
    await task


def test_tiny_wide_and_tall_round_halves_up_like_the_screen() -> None:
    """512 × 9/16 is 4.5 grid steps: the screen's Math.round says 320, so must the render."""
    from jbrain.image_gen.render import _dims

    assert _dims("wide", "tiny") == (512, 320)
    assert _dims("tall", "tiny") == (320, 512)


async def test_a_refused_render_keeps_the_warm_model_on_its_timer(
    tmp_path: Path, drops: list[str]
) -> None:
    """Refusal cancels nothing it does not restore: the warm model still unloads on time."""
    clock = _IdleClock(120.0)
    model = catalog.get(GEN_MODEL)
    assert model is not None
    reads = _free(_FLOOR_GB + _COLOAD_GB + 1, _FLOOR_GB + 1.0)
    svc, _, _, gateway = _service(
        FakeImageGen(),
        _provision(tmp_path),
        read_memory=reads,
        idle_unload_s=120.0,
        sleep=clock.sleep,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    with pytest.raises(NoRoomError):
        await svc.generate(_OWNER, prompt="y", aspect="square", resolution="tiny")
    await _settle()
    assert gateway.frees == []
    clock.expire.set()
    await _settle()
    assert gateway.frees == [(True, True)], "the timer was re-armed and fired"


async def test_a_keep_warm_change_during_a_render_is_applied_after_it(
    tmp_path: Path, drops: list[str]
) -> None:
    """The late window: the render has read the old keep-warm when the owner picks "unload
    right away". Settings returns at once; the render re-applies the new value once armed."""
    setting = [300.0]
    svc_box: list[ImageRenderService] = []

    async def load() -> float:
        value = setting[0]
        if value == 300.0:
            setting[0] = 0.0
            await svc_box[0].apply_keep_warm()  # lock held: flags it and returns
        return value

    svc, _, _, gateway = _service(FakeImageGen(), _provision(tmp_path), keep_warm_loader=load)
    svc_box.append(svc)
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    assert gateway.frees == [(True, True)], "re-applied 0 after arming the stale 300"


async def test_a_second_cancel_mid_cleanup_still_holds_the_lock_until_released(
    tmp_path: Path, drops: list[str]
) -> None:
    """Canceled twice (a cancel scope, shutdown): the cleanup still finishes, and the next
    render waits for it, so A's free never lands in the middle of B."""
    events: list[str] = []
    started = asyncio.Event()

    class _Hangs(FakeImageGen):
        async def generate(self, spec: object, on_progress: object = None) -> bytes:  # type: ignore[override]
            if not events:
                events.append("A-start")
                started.set()
                await asyncio.Event().wait()
            events.append("B-start")
            return await super().generate(spec, on_progress)  # type: ignore[arg-type]

    svc, _, _, gateway = _service(_Hangs(), _provision(tmp_path))

    async def slow_interrupt() -> None:
        events.append("interrupt")
        await asyncio.sleep(0.05)

    async def slow_free(*, unload_models: bool = True, free_memory: bool = True) -> None:
        await asyncio.sleep(0.05)
        events.append("free")

    gateway.interrupt = slow_interrupt  # type: ignore[method-assign]
    gateway.free = slow_free  # type: ignore[method-assign]
    a = asyncio.create_task(svc.generate(_OWNER, prompt="a", aspect="square", resolution="tiny"))
    await started.wait()
    b = asyncio.create_task(svc.generate(_OWNER, prompt="b", aspect="square", resolution="tiny"))
    await asyncio.sleep(0)
    a.cancel()
    await asyncio.sleep(0.01)
    a.cancel()  # lands during the cleanup's interrupt
    with pytest.raises(asyncio.CancelledError):
        await a
    await b
    assert events.index("free") < events.index("B-start"), events


async def test_a_refusal_applies_a_keep_warm_change_that_landed_meanwhile(
    tmp_path: Path, drops: list[str]
) -> None:
    """The owner picks "unload right away" while a refused admission holds the lock: the
    warm model is released, not left loaded with no timer."""
    setting = [300.0]
    reads = _free(_FLOOR_GB + _COLOAD_GB + 1, _FLOOR_GB + 1.0)

    async def load() -> float:
        return setting[0]

    svc, _, _, gateway = _service(
        FakeImageGen(),
        _provision(tmp_path),
        read_memory=reads,
        keep_warm_loader=load,
        sleep=_never_wakes,
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    assert gateway.frees == []
    setting[0] = 0.0
    with pytest.raises(NoRoomError):
        await svc.generate(_OWNER, prompt="y", aspect="square", resolution="tiny")
    assert gateway.frees == [(True, True)]


async def test_to_completion_keeps_a_cancel_that_lands_as_the_work_finishes() -> None:
    """A request canceled in the very tick its cleanup ends is still canceled."""
    from jbrain.image_gen.render import _to_completion

    caller = asyncio.current_task()
    assert caller is not None

    async def work() -> None:
        caller.cancel()

    with pytest.raises(asyncio.CancelledError):
        await _to_completion(work())


async def _never_wakes(_: float) -> None:
    """A sleep that outlasts the test, so the keep-warm timer can't unload between renders."""
    await asyncio.Event().wait()


async def test_the_hd_model_renders_generate_and_edit_through_its_own_graphs(
    tmp_path: Path, drops: list[str]
) -> None:
    fake = FakeImageGen()
    svc, repo, _, _ = _service(fake, _provision(tmp_path, GEN_HD_MODEL))
    row = await svc.generate(
        _OWNER, prompt="a fox", aspect="square", resolution="large", model=GEN_HD_MODEL
    )
    assert row.model == GEN_HD_MODEL and row.steps == 4
    assert fake.last_gen is not None and fake.last_gen.model == GEN_HD_MODEL
    await svc.edit(
        _OWNER,
        prompt="add a hat",
        source_bytes=b"s",
        source_sha="s",
        resolution="medium",
        model=EDIT_HD_MODEL,
    )
    assert fake.last_edit is not None and fake.last_edit.model == EDIT_HD_MODEL
    assert repo.inserted is not None and repo.inserted["model"] == EDIT_HD_MODEL


async def test_a_model_of_the_wrong_graph_is_refused_before_any_spend(
    tmp_path: Path, drops: list[str]
) -> None:
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path, GEN_HD_MODEL))
    with pytest.raises(RenderValidationError, match="generate model"):
        await svc.generate(
            _OWNER, prompt="x", aspect="square", resolution="tiny", model=EDIT_HD_MODEL
        )
    with pytest.raises(RenderValidationError, match="edit model"):
        await svc.edit(
            _OWNER,
            prompt="x",
            source_bytes=b"s",
            source_sha="s",
            resolution="tiny",
            model="ace-step-1.5-turbo",
        )
    assert fake.last_gen is None and fake.last_edit is None


async def test_a_missing_hd_model_names_itself_and_the_pwa_fix(tmp_path: Path) -> None:
    """Only the 4B is on the box: HD is refused by name, and the standard model still runs."""
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path))
    with pytest.raises(ModelNotInstalledError, match=r"klein 9B.*Ops → Update"):
        await svc.generate(
            _OWNER, prompt="x", aspect="square", resolution="tiny", model=GEN_HD_MODEL
        )
    assert svc.installed(GEN_MODEL) and not svc.installed(GEN_HD_MODEL)


async def test_switching_between_4b_and_9b_frees_the_other_warm_model_first(
    tmp_path: Path, drops: list[str]
) -> None:
    """Different files, so the warm 4B costs the 9B render nothing to free; it must go first or
    the two would sit in memory together."""
    root = tmp_path
    _provision(root)
    _provision(root, GEN_HD_MODEL)
    svc, _, _, gateway = _service(
        FakeImageGen(), str(root), idle_unload_s=300.0, sleep=_never_wakes
    )
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    assert gateway.frees == []  # the 4B stays warm
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny", model=GEN_HD_MODEL)
    assert len(gateway.frees) == 1


async def test_the_retired_nsfw_ids_are_refused_by_both_graphs(tmp_path: Path) -> None:
    """Retired, the NSFW ids reach neither graph, even with the 9B they rode installed."""
    _provision(tmp_path, GEN_HD_MODEL)
    svc, _, _, _ = _service(FakeImageGen(), str(tmp_path), sleep=_never_wakes)
    with pytest.raises(RenderValidationError):
        await svc.generate(
            _OWNER, prompt="x", aspect="square", resolution="tiny", model="flux2-klein-9b-nsfw"
        )
    with pytest.raises(RenderValidationError):
        await svc.edit(
            _OWNER,
            prompt="x",
            source_bytes=b"s",
            source_sha="s",
            resolution="tiny",
            model="flux2-klein-9b-nsfw-edit",
        )


# -- a caller with a deadline of its own (a creature's dream picture, GROWBOT_UPSTREAM U2) ------


async def test_a_render_that_will_not_wait_is_busy_while_another_holds_the_lock(
    tmp_path: Path, drops: list[str]
) -> None:
    started, release = asyncio.Event(), asyncio.Event()

    class _Slow(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            started.set()
            await release.wait()
            return await super().generate(spec, on_progress)

    async def keep() -> float:
        return 600.0

    svc, _, _, _ = _service(_Slow(), _provision(tmp_path), keep_warm_loader=keep)
    song = asyncio.create_task(svc.render_generate(prompt="x", aspect="square", resolution="tiny"))
    await started.wait()
    with pytest.raises(RenderBusyError):
        await svc.render_generate(prompt="y", aspect="square", resolution="tiny", lock_wait_s=0)
    with pytest.raises(RenderBusyError):
        await svc.render_generate(prompt="y", aspect="square", resolution="tiny", lock_wait_s=0.05)
    with pytest.raises(RenderBusyError):
        await svc.warm()
    release.set()
    await song
    # Once it is free (after the core's own tidy-up, which takes the lock a moment), a bounded
    # wait renders as any other.
    png, _, _ = await svc.render_generate(
        prompt="y", aspect="square", resolution="tiny", lock_wait_s=2
    )
    assert png.startswith(b"\x89PNG")


async def test_a_bounded_wait_renders_once_the_lock_comes_free_in_time(
    tmp_path: Path, drops: list[str]
) -> None:
    started, release = asyncio.Event(), asyncio.Event()

    class _Slow(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            if not started.is_set():
                started.set()
                await release.wait()
            return await super().generate(spec, on_progress)

    svc, _, _, _ = _service(_Slow(), _provision(tmp_path))
    first = asyncio.create_task(svc.render_generate(prompt="x", aspect="square", resolution="tiny"))
    await started.wait()
    second = asyncio.create_task(
        svc.render_generate(prompt="y", aspect="square", resolution="tiny", lock_wait_s=5)
    )
    await asyncio.sleep(0)
    release.set()
    await first
    png, spec, _ = await second
    assert png.startswith(b"\x89PNG") and spec.prompt == "y"


async def test_steps_override_is_bounded_by_the_catalogs(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path))
    _, spec, _ = await svc.render_generate(prompt="x", aspect="square", resolution="tiny", steps=1)
    assert spec.steps == 1 and fake.last_gen is not None and fake.last_gen.steps == 1
    most = catalog.get(GEN_MODEL).steps  # type: ignore[union-attr]
    for bad in (0, most + 1):
        with pytest.raises(RenderValidationError):
            await svc.render_generate(prompt="x", aspect="square", resolution="tiny", steps=bad)


async def test_warm_loads_the_model_with_one_tiny_step_and_leaves_it_warm(
    tmp_path: Path, drops: list[str]
) -> None:
    fake = FakeImageGen()

    async def keep() -> float:
        return 600.0

    svc, _, _, _ = _service(fake, _provision(tmp_path), keep_warm_loader=keep)
    assert await svc.warm() is True
    assert fake.last_gen is not None
    assert fake.last_gen.steps == 1 and (fake.last_gen.width, fake.last_gen.height) == (512, 512)
    assert svc._warm is not None  # noqa: SLF001


async def test_warm_does_nothing_when_the_owner_keeps_nothing_warm(
    tmp_path: Path, drops: list[str]
) -> None:
    fake = FakeImageGen()

    async def keep() -> float:
        return 0.0

    svc, _, _, _ = _service(fake, _provision(tmp_path), keep_warm_loader=keep)
    assert await svc.warm() is False
    assert fake.last_gen is None


async def test_warm_refuses_when_there_is_no_room(tmp_path: Path, drops: list[str]) -> None:
    fake = FakeImageGen()

    async def keep() -> float:
        return 600.0

    svc, _, _, _ = _service(
        fake, _provision(tmp_path), keep_warm_loader=keep, read_memory=_free(_FLOOR_GB + 1)
    )
    with pytest.raises(NoRoomError):
        await svc.warm()
    assert fake.last_gen is None


async def test_a_render_that_will_not_wait_is_busy_while_a_woken_waiter_has_not_run(
    tmp_path: Path, drops: list[str]
) -> None:
    """Released, with a waiter woken but not yet run: the gate went straight to that waiter, so
    it still reads held, and an acquire would queue behind that waiter's whole render."""

    async def keep() -> float:
        return 600.0

    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path), keep_warm_loader=keep)
    lock = svc._lock  # noqa: SLF001
    await lock.acquire()
    waiter = asyncio.create_task(lock.acquire())
    await asyncio.sleep(0)
    lock.release()
    assert lock.locked() and not waiter.done()
    with pytest.raises(RenderBusyError):
        await svc.warm()
    await waiter
    lock.release()


async def test_a_render_for_the_warm_weights_goes_before_one_that_would_swap_them(
    tmp_path: Path, drops: list[str]
) -> None:
    """A builder's second 4B picture queued behind a 9B one: the gate lets it reuse the warm 4B
    first, so the box swaps weights once instead of twice."""
    started, release = asyncio.Event(), asyncio.Event()
    order: list[str] = []

    class _Slow(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            order.append(spec.model)
            if len(order) == 1:
                started.set()
                await release.wait()
            return await super().generate(spec, on_progress)

    async def keep() -> float:
        return 600.0

    _provision(tmp_path, GEN_HD_MODEL)
    svc, _, _, _ = _service(_Slow(), _provision(tmp_path), keep_warm_loader=keep)

    def render(model: str) -> asyncio.Task[object]:
        return asyncio.create_task(
            svc.render_generate(prompt="x", aspect="square", resolution="tiny", model=model)
        )

    first = render(GEN_MODEL)
    await started.wait()
    hd = render(GEN_HD_MODEL)
    await asyncio.sleep(0)
    again = render(GEN_MODEL)
    await asyncio.sleep(0)
    assert svc.busy()
    release.set()
    await asyncio.gather(first, hd, again)
    assert order == [GEN_MODEL, GEN_MODEL, GEN_HD_MODEL]


class _Card:
    """A render's card as the stage sink sees it."""

    def __init__(self) -> None:
        self.started = False
        self.stages: list[str] = []
        self.loads: list[tuple[float, float]] = []
        self.loaded = asyncio.Event()

    def stage(self, label: str, done: int, total: int, *, before_start: bool) -> None:
        self.stages.append(label)

    def load(self, loaded_gb: float, of_gb: float) -> None:
        self.loads.append((loaded_gb, of_gb))
        self.loaded.set()


async def test_a_waiting_render_tells_its_card_what_it_waits_on_frees_and_loads(
    tmp_path: Path, drops: list[str]
) -> None:
    """The card had read "Waiting for the music model" through the queue, the swap and the
    load alike (owner 2026-12-22): each now says itself, on the waiting render's own card."""
    started, release = asyncio.Event(), asyncio.Event()

    class _Slow(FakeImageGen):
        async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
            if not started.is_set():
                started.set()
                await release.wait()
            else:
                # Long enough for the watchdog to take a reading mid-load.
                await asyncio.wait_for(card.loaded.wait(), timeout=5)
            return await super().generate(spec, on_progress)

    async def keep() -> float:
        return 600.0

    _provision(tmp_path, GEN_HD_MODEL)
    holder_card, card = _Card(), _Card()
    svc, _, _, _ = _service(_Slow(), _provision(tmp_path), keep_warm_loader=keep)

    async def render(model: str, sink: _Card) -> None:
        with stage.reporting(sink):
            await svc.render_generate(prompt="x", aspect="square", resolution="tiny", model=model)

    first = asyncio.create_task(render(GEN_MODEL, holder_card))
    await started.wait()
    hd = asyncio.create_task(render(GEN_HD_MODEL, card))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, hd)
    klein = catalog.get(GEN_MODEL).label.split(" · ")[0]  # type: ignore[union-attr]
    hd_name = catalog.get(GEN_HD_MODEL).label.split(" · ")[0]  # type: ignore[union-attr]
    assert card.stages[:3] == [
        f"Queued behind {klein}, 1 ahead",
        f"Freeing {klein} to make room",
        f"Loading {hd_name}",
    ]
    assert card.loads and all(of == catalog.get(GEN_HD_MODEL).vram_gb for _, of in card.loads)  # type: ignore[union-attr]
    assert holder_card.stages == [f"Loading {klein}"]


async def test_a_render_s_card_hears_nothing_from_the_restart_it_leaves_behind(
    tmp_path: Path, drops: list[str]
) -> None:
    """A render that keeps nothing warm leaves a restart check in the background, minutes of
    work after the card is done: it runs in a fresh context, so it says nothing to that card
    (or to whatever tool the turn runs next)."""
    process = _FakeComfyUiProcess(8.8)
    card = _Card()
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path), comfyui_process=process)
    with stage.reporting(card):
        await svc.render_generate(prompt="x", aspect="square", resolution="tiny")
    await asyncio.gather(*svc._background)  # noqa: SLF001
    assert process.restarts == 1
    assert "Restarting ComfyUI to free memory" not in card.stages


async def test_the_idle_unload_runs_without_the_render_s_card(
    tmp_path: Path, drops: list[str]
) -> None:
    async def keep() -> float:
        return 600.0

    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path), keep_warm_loader=keep)
    with stage.reporting(_Card()):
        await svc.render_generate(prompt="x", aspect="square", resolution="tiny")
    idle = svc._idle_task  # noqa: SLF001
    assert idle is not None and stage._sink not in idle.get_context()  # noqa: SLF001


async def test_a_new_picture_fits_where_the_box_had_room_beside_gufo(
    tmp_path: Path, drops: list[str]
) -> None:
    """Owner, 2026-12-24: with 18.3 GB above the floor beside Gufo every dream picture was
    refused against the edit's 22 GB. A new picture books its own measured figure; an edit,
    which was never measured cold, keeps the larger one."""
    fake = FakeImageGen()
    svc, _, _, _ = _service(fake, _provision(tmp_path), read_memory=_free(24.3))
    await svc.generate(_OWNER, prompt="x", aspect="square", resolution="tiny")
    assert fake.last_gen is not None
    edit = catalog.get("flux2-klein-4b-edit")
    assert edit is not None and edit.coload_gb > 24.3 - 6.0 >= _COLOAD_GB


@pytest.fixture
def tracked(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Every call `model_calls.track` was asked to record, by its arguments."""
    seen: list[dict[str, object]] = []

    @contextlib.asynccontextmanager
    async def track(caller: str, label: str, **kw: object) -> AsyncIterator[None]:
        seen.append({"caller": caller, "label": label, **kw, "scope": model_calls.current()})
        yield

    monkeypatch.setattr(model_calls, "track", track)
    return seen


async def test_a_render_is_listed_on_box_vitals_with_its_prompt_and_size(
    tmp_path: Path, drops: list[str], tracked: list[dict[str, object]]
) -> None:
    """Box vitals lists a render like a model call: what it was asked, its model, its size,
    and what asked for it (owner, 2027-01-01: "their prompt and where they're going")."""
    svc, _, _, _ = _service(FakeImageGen(), _provision(tmp_path))
    with model_calls.about(purpose="Painting a theme background"):
        await svc.generate(_OWNER, prompt="a fox\nin snow", aspect="portrait", resolution="medium")
    await svc.edit(_OWNER, prompt="add a hat", source_bytes=b"s", source_sha="s", resolution="tiny")

    made, edited = tracked
    assert made["caller"] == model_calls.RENDER
    assert (made["kind"], made["model"], made["activity"]) == (
        "image render",
        GEN_MODEL,
        model_calls.IMAGES,
    )
    assert made["prompt"] == "a fox\nin snow"
    assert made["detail"] == "768×1024, 4 steps"
    scope = made["scope"]
    assert isinstance(scope, model_calls.About) and scope.purpose == "Painting a theme background"
    assert (edited["kind"], edited["prompt"], edited["detail"]) == (
        "image edit",
        "add a hat",
        "edit · 4 steps",
    )
