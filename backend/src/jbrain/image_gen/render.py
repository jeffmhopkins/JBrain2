"""The shared image-render core: the resolution/seed logic, the co-load memory budget, the
blob put, and the RLS-scoped `generated_images` insert — one render path for the direct owner
API (`api/images_render.py`) and the debug console's probe (docs/archive/IMAGE_LAUNCHER_PLAN.md).

**A render never evicts the LLM.** The owner's rule (2026-12-13): an image that costs the main
model is useless to them. So the catalog is sized to fit beside it (FLUX.2 klein 4B), and this
module enforces the fit three ways instead of making room:

  1. **Before** — the render starts only when the box's FREE memory (page cache counted as
     used, `host_metrics.read_memory_gb`) clears the host floor by the model's `coload_gb`.
     Otherwise it is refused with the numbers, and nothing is loaded.
  2. **During** — a watchdog samples free memory every second, drops the page-cache copy the
     weight load leaves behind (the second copy that made the old Qwen loads double-resident),
     and interrupts ComfyUI if free memory ever falls to the floor.
  3. **After** — a successful render leaves the model warm for the owner's keep-warm time
     (Settings, default five minutes; "never" keeps it until freed, for an RPG session) so a
     batch of portraits loads it once, then ComfyUI's models are freed and their page cache
     dropped. A failed or floor-stopped render releases at once (owner, 2026-12-13). ComfyUI's
     own free has not always given the memory back, so where the room is wanted (the idle
     unload, a render that would not fit, Settings "free memory") a ComfyUI still holding more
     than an idle one after its free is restarted (`comfyui_restart`).

The service takes an explicit `SessionContext`, not a `ToolContext`: each caller owns source
resolution and its own RLS scope. Validation/not-installed/no-room surface as typed exceptions
the caller maps to its surface, while `ImageGenError`/`ImageGenInterrupted` propagate.

No LLM call here (CLAUDE.md rule 1 n/a), all bytes go through the `BlobStore` (rule 2), and the
insert runs on a caller-scoped session under the owner-only firewall (rule 3)."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import dataclasses
import math
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import box_events, model_calls
from jbrain.db.session import SessionContext, scoped_session
from jbrain.host_metrics import read_memory_gb
from jbrain.image_gen import catalog, stage, weights
from jbrain.image_gen.catalog import ImageModel
from jbrain.image_gen.comfyui import (
    EditSpec,
    GenSpec,
    ImageGen,
    ImageGenError,
    MusicSpec,
    OnProgress,
)
from jbrain.image_gen.comfyui_restart import ComfyUiProcess
from jbrain.image_gen.gateway import ComfyUiGatewayError, ComfyUiMemory
from jbrain.image_gen.gufo_music import (
    YUE2_BEAT_CHECKED,
    YUE2_LANGUAGES,
    YUE2_MAX_S,
    YUE2_MODEL,
    GufoMusic,
    GufoMusicMemoryError,
    GufoMusicResult,
    GufoMusicSpec,
    score_header,
)
from jbrain.image_gen.render_gate import GateBusyError, RenderGate
from jbrain.llm import admission, gpu_guard, local_catalog, local_weights
from jbrain.llm import engine as engine_mod
from jbrain.models.images import GeneratedImage, GeneratedImageRepo
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music import splice
from jbrain.music.loop import LoopError
from jbrain.storage import BlobStore

log = structlog.get_logger()

GEN_MODEL = "flux2-klein-4b"
EDIT_MODEL = "flux2-klein-4b-edit"
# The high-def klein, a per-render switch like ACE-Step XL (owner, 2026-12-15).
GEN_HD_MODEL = "flux2-klein-9b"
EDIT_HD_MODEL = "flux2-klein-9b-edit"
# The image models a request may name, per graph; blank is the first of them switched on and
# installed, the standard 4B before the HD.
GEN_ORDER: tuple[str, ...] = (GEN_MODEL, GEN_HD_MODEL)
EDIT_ORDER: tuple[str, ...] = (EDIT_MODEL, EDIT_HD_MODEL)
GEN_MODELS: frozenset[str] = frozenset(GEN_ORDER)
EDIT_MODELS: frozenset[str] = frozenset(EDIT_ORDER)
MUSIC_MODEL = "ace-step-1.5-turbo"
MUSIC_XL_MODEL = "ace-step-1.5-xl-turbo"
# The ACE-Step models a request may name; blank is the first of them that is switched on.
MUSIC_MODELS: frozenset[str] = frozenset({MUSIC_MODEL, MUSIC_XL_MODEL})
# Every music model in the order `usable_music_models` reports them: ACE-Step first.
MUSIC_ORDER: tuple[str, ...] = (MUSIC_MODEL, MUSIC_XL_MODEL, YUE2_MODEL)

# A track's length bounds. ACE-Step goes to ten minutes; eight is the owner's longest ask
# (2026-12-14: "5 to 8 minutes"). Every second is latent the render holds at once, so the
# admission's per-minute cost, not this bound, decides whether a long one fits beside the LLM.
MUSIC_MIN_S = 10.0
MUSIC_MAX_S = 480.0
MUSIC_BPM_RANGE = (40, 200)
# The defaults when the caller leaves tempo or key to the box: a slow minor, the ambient case.
MUSIC_DEFAULT_BPM = 90
MUSIC_DEFAULT_KEY = "D minor"
MUSIC_DEFAULT_METRE = "4"
# The launcher's length when a caller leaves it to the model, which ACE-Step can't.
MUSIC_DEFAULT_S = 60.0
# The text encoder's own vocabularies (ComfyUI's TextEncodeAceStepAudio1.5 combos); a value
# outside them would be rejected by ComfyUI after the model had loaded.
MUSIC_KEYS: frozenset[str] = frozenset(
    f"{root} {quality}"
    for quality in ("major", "minor")
    for root in (
        "C",
        "C#",
        "Db",
        "D",
        "D#",
        "Eb",
        "E",
        "F",
        "F#",
        "Gb",
        "G",
        "G#",
        "Ab",
        "A",
        "A#",
        "Bb",
        "B",
    )
)
MUSIC_METRES: frozenset[str] = frozenset({"2", "3", "4", "6"})
MUSIC_MEDIA_TYPE = "audio/mpeg"
# The codes ComfyUI's TextEncodeAceStepAudio1.5 node accepts for the lyrics' language; a code
# it doesn't list fails the whole graph, so it is checked here, before any spend.
MUSIC_LANGUAGES: frozenset[str] = frozenset(
    {
        *("ar", "az", "bg", "bn", "ca", "cs", "da", "de", "el", "en", "es", "fa", "fi", "fr"),
        *("he", "hi", "hr", "ht", "hu", "id", "is", "it", "ja", "ko", "la", "lt", "ms", "ne"),
        *("nl", "no", "pa", "pl", "pt", "ro", "ru", "sa", "sk", "sr", "sv", "sw", "ta", "te"),
        *("th", "tl", "tr", "uk", "ur", "vi", "yue", "zh", "unknown"),
    }
)
MUSIC_DEFAULT_LANGUAGE = "en"
# A track's seed travels through the Music launcher as a JavaScript number, exact only to 2**53:
# a wider one would come back rounded from "Reuse" and render a different track.
MUSIC_SEED_BITS = 53

# A bigint seed: positive and within the model's accepted range (random when absent).
_SEED_BITS = 63

# aspect → (width_frac, height_frac) of a resolution's edge (the LONG side is always the
# full edge). square is 1:1; portrait/landscape are a gentle 3:4; wide/tall are a dramatic
# 16:9 (cinematic / phone-tall). Scaled by the edge below and snapped to multiples of 64.
_ASPECTS: dict[str, tuple[float, float]] = {
    "square": (1.0, 1.0),
    "portrait": (0.75, 1.0),
    "landscape": (1.0, 0.75),
    "tall": (0.5625, 1.0),
    "wide": (1.0, 0.5625),
    # A phone's own shape (9:20) for the chat's background pictures (theme_backgrounds.py);
    # not offered on the Images screen or to jerv, which keep the five above.
    "phone": (0.45, 1.0),
}
_DEFAULT_ASPECT = "square"

# resolution → (generate square-edge px, edit total-megapixels). The edit budgets match the
# generate pixel counts (512² ≈ 0.26 MP, 768² ≈ 0.6 MP, 1024² ≈ 1 MP, 1280² ≈ 1.6 MP) so one
# resolution means
# one activation/decode cost whichever way the image is made — the cost `coload_gb` budgets.
# There is no preset below 512: klein's faces and detail go to mush at 256 and the fixed costs
# (prompt encode, model overhead) stop it being much faster, so a caller wanting 256 resizes a
# 512 render where it shows it (owner, 2026-12-13).
_RESOLUTIONS: dict[str, tuple[int, float]] = {
    "tiny": (512, 0.26),
    "small": (768, 0.6),
    "medium": (1024, 1.0),
    "large": (1280, 1.6),
}
_DEFAULT_RESOLUTION = "medium"

# How often the watchdog samples memory and drops the weights' page-cache copy. A load reads
# ~16 GB at several GB/s, so a second keeps the cache copy to a few GB at any moment.
_WATCH_INTERVAL_S = 1.0
# How long a model stays loaded after a render before it unloads itself, when no keep-warm
# setting is wired: long enough that a run of portraits pays the ~16 GB load once, short enough
# that it is gone between sessions. A negative keep-warm (the setting's "never") arms no timer.
IDLE_UNLOAD_S = 300.0
# After freeing a different warm model: how long to wait for its memory to come back, in steps.
_FREED_POLL_S = 0.25
_FREED_POLLS = 12
# What a render still adds with its weights warm: activations and the decode. Warm klein 4B
# pictures peaked under 7 GB (2026-12-13) and a sung ACE-Step XL track took 5.9 GB (2026-12-14).
# A model whose `coload_gb` sits closer than this to its weights, as klein 4B's now does, would
# be waved through on the difference alone.
_WARM_MIN_GB = 7.0
# What ComfyUI may still hold after a free, in its container's RAM or its GPU pool, before it is
# restarted. Its container held 0.7 GB fresh and 6.4-8.9 GB after an unload (2026-12-21), 3.3 GB
# at the least (2026-12-23).
_COMFYUI_HELD_RESTART_GB = 3.0
# ComfyUI acts on a free from its worker loop a moment after answering it: read its hold this
# long after, and once more before restarting, so a slow free is rarely mistaken for a short one.
_COMFYUI_FREE_SETTLE_S = 2.0

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# (total_gb, used_gb) with page cache counted as used, or None when unreadable.
MemoryReader = Callable[[], tuple[float, float] | None]

# The ComfyUI-backed catalog's backend; YuE2's is "gufo" (catalog.ImageModel.backend).
COMFYUI_BACKEND = "comfyui"
GUFO_BACKEND = "gufo"
# How long a Settings action waits for a render it interrupted to let go of the lock before it
# returns anyway: it must not hang behind a six-minute song.
SETTINGS_FREE_WAIT_S = 30.0
_SETTINGS_FREE_FLOOR_S = 2.0


class GufoMemory(Protocol):
    """YuE2's process as the core sees it (`gufo_music.GufoMusicMemory`): unload only."""

    async def unload_if_running(self) -> bool: ...


class RenderValidationError(Exception):
    """A request the service refuses BEFORE any spend — a bad aspect/resolution. The message is
    the caller-facing reason; each caller maps it to its surface (string / 400)."""


class ModelNotInstalledError(Exception):
    """The model's weight files are not on this box. The message says how to get them."""


class RenderBusyError(Exception):
    """Another render held the lock past what this one was willing to wait (`lock_wait_s`): a
    caller with a deadline of its own (a creature's dream picture) answers "not now" rather
    than queueing behind a song."""


class NoRoomError(Exception):
    """The render would not fit beside what is resident, or memory fell to the floor mid-render
    and the watchdog stopped it. The message carries the numbers, because "not enough memory"
    alone is the answer that sends the owner looking for a shell.

    `model_id` is set only on an admission refusal for room, the one a caller can act on: with
    a picture model's weights nearly all of its need, only a smaller model asks for less (a
    track also asks for less when shorter)."""

    def __init__(self, message: str, *, model_id: str | None = None) -> None:
        super().__init__(message)
        self.model_id = model_id


@dataclass
class RenderStats:
    """What one render cost, logged for every render and returned by the debug probe: the
    measurement `coload_gb` is meant to be replaced by."""

    model: str
    free_before_gb: float
    min_free_gb: float
    seconds: float = 0.0
    page_cache_dropped_gb: float = 0.0
    samples: list[float] = field(default_factory=list)

    @property
    def peak_gb(self) -> float:
        """The most memory the render took at once: how far free memory fell."""
        return round(self.free_before_gb - self.min_free_gb, 1)


def _snap64(value: float) -> int:
    """Round to the nearest multiple of 64 (>=64), halves up: divisible by FLUX.2's 16-px
    latent patch with margin. Halves up, not Python's half-to-even `round`, so the Images
    screen's `Math.round` preview names the size this renders (tiny 9:16 is 320×512)."""
    return max(64, math.floor(value / 64 + 0.5) * 64)


def _dims(aspect: str | None, resolution: str | None) -> tuple[int, int] | None:
    """The (w, h) in px for an aspect at a resolution, snapped to multiples of 64;
    None when either the aspect or the resolution is unrecognized (the caller errors)."""
    ratio = _ASPECTS.get(aspect or _DEFAULT_ASPECT)
    res = _RESOLUTIONS.get(resolution or _DEFAULT_RESOLUTION)
    if ratio is None or res is None:
        return None
    edge = res[0]
    long_frac, short_frac = ratio
    return _snap64(edge * long_frac), _snap64(edge * short_frac)


def _megapixels(resolution: str | None) -> float:
    """The edit path's total-pixel budget for a (pre-validated) resolution."""
    return _RESOLUTIONS[resolution or _DEFAULT_RESOLUTION][1]


def _resolve_seed(raw: object, bits: int = _SEED_BITS) -> int:
    """The seed to use AND record: the caller's value when given, else a fresh random
    one (so a random result stays reproducible)."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        # The row's seed column is a signed BIGINT: a value past it would render and then
        # fail the insert, after the GPU work was spent.
        if not 0 <= raw < 2**bits:
            raise RenderValidationError(f"seed must be between 0 and {2**bits - 1}.")
        return raw
    return secrets.randbits(bits)


def _png_dims(data: bytes) -> tuple[int, int] | None:
    """The (width, height) from a PNG's IHDR, or None if it isn't a PNG we can read. Used to
    record the ACTUAL output size: an edit scales the source to a megapixel budget preserving
    its aspect, so the output dims differ from the requested preset."""
    if len(data) < 24 or data[:8] != _PNG_SIGNATURE:
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return (width, height) if width > 0 and height > 0 else None


def _music_spec(
    *,
    prompt: str,
    duration_s: float,
    bpm: int | None,
    keyscale: str | None,
    timesignature: str | None,
    seed: object,
    lyrics: str | None = None,
    language: str | None = None,
    model: str | None = None,
) -> MusicSpec:
    """The validated request, defaults filled, before any spend. `steps` is the model's."""
    if not prompt.strip():
        raise RenderValidationError("prompt is required.")
    if not MUSIC_MIN_S <= duration_s <= MUSIC_MAX_S:
        raise RenderValidationError(
            f"length must be between {MUSIC_MIN_S:g} and {MUSIC_MAX_S:g} seconds."
        )
    low, high = MUSIC_BPM_RANGE
    tempo = MUSIC_DEFAULT_BPM if bpm is None else bpm
    if not low <= tempo <= high:
        raise RenderValidationError(f"bpm must be between {low} and {high}.")
    key = keyscale or MUSIC_DEFAULT_KEY
    if key not in MUSIC_KEYS:
        raise RenderValidationError('key must be a root and major or minor, like "D minor".')
    metre = timesignature or MUSIC_DEFAULT_METRE
    if metre not in MUSIC_METRES:
        raise RenderValidationError("time signature must be one of 2, 3, 4 or 6.")
    model_id = model or MUSIC_MODEL
    if model_id not in MUSIC_MODELS:
        raise RenderValidationError(f"model {model_id!r} isn't a music model.")
    lang = language or MUSIC_DEFAULT_LANGUAGE
    if lang not in MUSIC_LANGUAGES:
        raise RenderValidationError(f"language {lang!r} isn't one ACE-Step knows.")
    return MusicSpec(
        prompt=prompt.strip(),
        duration_s=float(duration_s),
        bpm=tempo,
        keyscale=key,
        timesignature=metre,
        steps=0,
        seed=_resolve_seed(seed, MUSIC_SEED_BITS),
        model=model_id,
        lyrics=(lyrics or "").strip(),
        language=lang,
    )


# What Box vitals lists a render as (`model_calls.RENDER`), in the owner's words.
IMAGE_RENDER = "image render"
IMAGE_EDIT = "image edit"
IMAGE_WARM_UP = "image model warm-up"
MUSIC_RENDER = "music render"
MUSIC_SKETCH = "music sketch"


def _music_prompt(prompt: str, lyrics: str) -> str:
    """A track's prompt as Box vitals shows it: the style, then the words it sings, if any."""
    return f"{prompt}\n\nLyrics:\n{lyrics}" if lyrics.strip() else prompt


def _name(model: ImageModel) -> str:
    return model.label.split(" · ")[0]


def _queued(ahead: int, holder: str) -> None:
    log.info("image_gen.render_queued", ahead=ahead, holder=holder)
    # A holder with no label is a free or its check (Settings, the idle unload, a lend back).
    behind = holder or "memory being freed"
    stage.report(f"Queued behind {behind}, {ahead} ahead", before_start=True)


def _free_gb(read_memory: MemoryReader) -> float | None:
    mem = read_memory()
    return None if mem is None else round(mem[0] - mem[1], 1)


async def _to_completion(coro: Coroutine[Any, Any, None]) -> None:
    """Await `coro` to the end even if this task is canceled meanwhile, then re-raise the
    cancel. Unlike a bare `shield`, the caller does not move on (and release its lock) while
    the work is still running."""
    task = asyncio.ensure_future(coro)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # Recorded even when the task finished in the same tick: the cancel is the
            # caller's, and swallowing it would let a timed-out request carry on.
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    task.result()


def length_gb(model: ImageModel, duration_s: float) -> float:
    """What a track of `duration_s` needs free beyond the model's `coload_gb`: the catalog's
    per-minute cost. Admission without it sized a 4 min track like a 10 s one, and a long XL
    render took the box down (2026-12-14)."""
    return model.coload_gb_per_min * duration_s / 60.0


def music_need_gb(model: ImageModel, duration_s: float) -> float:
    """A cold track's whole admission figure, for the probe and status to report."""
    return model.coload_gb + length_gb(model, duration_s)


class ImageRenderService:
    """The shared generate/edit core, constructed once in main.py on the ComfyUI gate.

    `maker` opens the RLS-scoped transaction each insert runs under. `models_dir` is the
    read-only weights mount: a model is installed when its files are there, and the watchdog
    drops their page cache. `read_memory`, `floor_gb`, `watch_interval` and `sleep` are the
    seams the tests drive the budget through."""

    def __init__(
        self,
        imagegen: ImageGen,
        blob_store: BlobStore,
        repo: GeneratedImageRepo,
        maker: async_sessionmaker[AsyncSession],
        comfyui_gateway: ComfyUiMemory,
        models_dir: str = "",
        *,
        music_repo: GeneratedMusicRepo | None = None,
        read_memory: MemoryReader = read_memory_gb,
        floor_gb: float = gpu_guard.MIN_FREE_GTT_GB,
        watch_interval: float = _WATCH_INTERVAL_S,
        idle_unload_s: float = IDLE_UNLOAD_S,
        keep_warm_loader: Callable[[], Awaitable[float]] | None = None,
        models_off_loader: Callable[[], Awaitable[frozenset[str]]] | None = None,
        ledger_room: Callable[[], Awaitable[float | None]] | None = None,
        render_pause: Callable[[], Awaitable[str | None]] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        gufo_music: GufoMusic | None = None,
        gufo_memory: GufoMemory | None = None,
        comfyui_process: ComfyUiProcess | None = None,
    ) -> None:
        self._imagegen = imagegen
        self._blob_store = blob_store
        self._repo = repo
        self._music_repo = music_repo or GeneratedMusicRepo()
        self._maker = maker
        self._comfyui_gateway = comfyui_gateway
        self._models_dir = models_dir
        self._read_memory = read_memory
        self._floor_gb = floor_gb
        self._watch_interval = watch_interval
        self._idle_unload_s = idle_unload_s
        # The owner's live setting, read after each render so a change applies to the next one
        # without a restart; `idle_unload_s` is the fallback when unset or unreadable.
        self._keep_warm_loader = keep_warm_loader
        # The models the owner switched off in Settings, read per request so a switch applies to
        # the next render without a restart.
        self._models_off_loader = models_off_loader
        # The set as last read, for the sync callers that ask which model a blank render would
        # get (`resolved`); every read refreshes it, so it is one render behind at worst.
        self._off_seen: frozenset[str] = frozenset()
        # Room the reservation ledger leaves, or None when it has no say (see `gufo_ledger_room`).
        self._ledger_room = ledger_room
        # Why renders are refused outright right now, or None (see `gufo_render_pause`).
        self._render_pause = render_pause
        self._sleep = sleep
        # YuE2 (docs/plans/YUE2_MUSIC_PLAN.md): its driver and its unload, None on a box
        # without the `gufo-music` service wiring.
        self._gufo_music = gufo_music
        self._gufo_memory = gufo_memory
        # ComfyUI's container, for the restart a free that leaves its memory held needs.
        self._comfyui_process = comfyui_process
        # The model a render is running now, read without the lock by `interrupt`.
        self._rendering: ImageModel | None = None
        # Whether YuE2's process may be up: from boot (one may outlive a restart of this
        # process) and from each song, until an unload is confirmed. Every ComfyUI release
        # checks llama-swap only while it is set, so a box that never sings pays no call.
        self._gufo_maybe_loaded = gufo_memory is not None
        # A Settings free that outlived its wait, kept so its outcome is still logged.
        self._background: set[asyncio.Task[None]] = set()
        # ComfyUI runs one prompt at a time, and two renders admitted against the same free
        # memory would each think they had all of it. The gate also lets a render for the warm
        # weights go before one that would swap them out (`render_gate`).
        self._lock = RenderGate(self._warm_key)
        # The catalog model ComfyUI holds from the last render, and the timer that unloads it.
        # Generate and edit load the same weights, so either one warms the other.
        self._warm: ImageModel | None = None
        self._idle_task: asyncio.Task[None] | None = None
        # Set when the owner changed keep-warm while a render held the lock: that render read
        # the setting before the change, so it re-applies once it has armed its timer.
        self._keep_changed = False

    def mark_cold(self, backend: str = COMFYUI_BACKEND) -> None:
        """Forget a warm model that something else freed (the Settings "free memory" action,
        ComfyUI stopped or recreated), so the next render budgets for a full load rather than the
        warm remainder. Only that backend's: a warm YuE2 is still loaded after ComfyUI's free."""
        if self._warm is not None and self._warm.backend != backend:
            return
        self._warm = None
        self._cancel_idle()

    def headroom(self) -> tuple[float | None, float]:
        """(free GB with page cache counted as used, the floor) — the two numbers `_admit`
        decides on, from the same reader, so a status display can never disagree with it."""
        return _free_gb(self._read_memory), self._floor_gb

    def busy(self) -> bool:
        """Whether a render holds ComfyUI now. An on-demand extra (a song's cover) checks this to
        refuse at once rather than queue for minutes behind a track."""
        return self._lock.busy()

    def is_warm(self, model_id: str) -> bool:
        """Whether `model_id`'s weights are loaded now, so its next render pays no load."""
        model = catalog.get(model_id)
        return model is not None and self._warm_for(model)

    def installed(self, model_id: str) -> bool:
        """Whether every weight file for `model_id` is on this box."""
        model = catalog.get(model_id)
        return model is not None and weights.is_provisioned(self._models_dir, model)

    async def models_off(self) -> frozenset[str]:
        """The catalog ids switched off in Settings. An unreadable setting reads as none off: a
        settings hiccup must not take every model away."""
        if self._models_off_loader is None:
            return frozenset()
        try:
            off = frozenset(await self._models_off_loader())
        except Exception:
            log.warning("image_gen.models_off_unreadable", exc_info=True)
            return frozenset()
        self._off_seen = off
        return off

    async def usable_music_models(self) -> list[str]:
        """The music models a new track may use right now (`MUSIC_ORDER`): installed, switched
        on, offered (not probe-only), and with their backend wired."""
        off = await self.models_off()
        usable = []
        for model_id in MUSIC_ORDER:
            entry = catalog.get(model_id)
            if entry is None or entry.probe_only or model_id in off:
                continue
            if entry.backend == GUFO_BACKEND and self._gufo_music is None:
                continue
            if self.installed(model_id):
                usable.append(model_id)
        return usable

    async def music_model(self, model: str | None) -> str:
        """The model a stored render runs: the one named, refused when it is switched off, or for
        a blank the first ACE-Step model switched on (a blank never means YuE2: make_loop and the
        launcher's older clients send one and need a bar grid)."""
        off = await self.models_off()
        if not model:
            for model_id in (MUSIC_MODEL, MUSIC_XL_MODEL):
                if model_id not in off:
                    return model_id
            raise RenderValidationError(
                "Both ACE-Step music models are switched off in Settings: switch one on there."
            )
        entry = catalog.get(model)
        if entry is not None and model in off:
            name = entry.label.split(" · ")[0]
            raise RenderValidationError(
                f"{name} is switched off in Settings: switch it on there, or use another model."
            )
        return model

    async def generate(
        self,
        ctx: SessionContext,
        *,
        prompt: str,
        aspect: str | None,
        resolution: str | None,
        seed: object = None,
        model: str | None = None,
        on_progress: OnProgress | None = None,
        agent_session_id: str | None = None,
    ) -> GeneratedImage:
        """Text→image within the co-load budget, stored as one immutable row under the
        caller's RLS scope, stamped with the agent session that asked (so a builder's render
        is its crew's). Returns the inserted row (or raises the typed errors)."""
        png, spec, _stats = await self.render_generate(
            prompt=prompt,
            aspect=aspect,
            resolution=resolution,
            seed=seed,
            model=model,
            on_progress=on_progress,
        )
        out_w, out_h = _png_dims(png) or (spec.width, spec.height)
        return await self._store(
            ctx,
            png=png,
            kind="generate",
            model=spec.model,
            prompt=prompt,
            source_sha256=None,
            width=out_w,
            height=out_h,
            steps=spec.steps,
            seed=spec.seed,
            agent_session_id=agent_session_id,
        )

    async def render_generate(
        self,
        *,
        prompt: str,
        aspect: str | None,
        resolution: str | None,
        seed: object = None,
        model: str | None = None,
        on_progress: OnProgress | None = None,
        steps: int | None = None,
        lock_wait_s: float | None = None,
        work: str = IMAGE_RENDER,
    ) -> tuple[bytes, GenSpec, RenderStats]:
        """The render without the store: the debug probe measures through this, so what it
        measures is exactly what the owner's renders do. `model` is a generate catalog id;
        blank is the standard 4B. `steps` overrides the catalog's (a warm-up's single step);
        `lock_wait_s` bounds the wait for another render's lock (RenderBusyError past it, at
        once for 0), for a caller that would rather answer "not now" than queue. `work` is what
        Box vitals lists it as."""
        entry = await self.image_model("generate", model)
        width, height = self._resolve_dims(aspect, resolution)
        if steps is not None and not 1 <= steps <= entry.steps:
            raise RenderValidationError(f"steps must be between 1 and {entry.steps}.")
        spec = GenSpec(
            prompt=prompt,
            width=width,
            height=height,
            steps=entry.steps if steps is None else steps,
            seed=_resolve_seed(seed),
            model=entry.id,
        )
        detail = f"{width}×{height}, {spec.steps} steps"
        async with self._budgeted(
            entry, detail, prompt=prompt, work=work, lock_wait_s=lock_wait_s
        ) as stats:
            png = await self._imagegen.generate(spec, on_progress)
        return png, spec, stats

    async def render_edit(
        self,
        *,
        prompt: str,
        source_bytes: bytes,
        resolution: str | None,
        extra_sources: Sequence[bytes] = (),
        seed: object = None,
        model: str | None = None,
        on_progress: OnProgress | None = None,
    ) -> tuple[bytes, EditSpec]:
        """The edit without the store, for a caller that keeps the picture elsewhere (an RPG
        portrait lives in its own namespace, not the owner's image gallery). `model` is an edit
        catalog id; blank is the standard 4B."""
        entry = await self.image_model("edit", model)
        if (resolution or _DEFAULT_RESOLUTION) not in _RESOLUTIONS:
            raise RenderValidationError("resolution must be one of: tiny, small, medium, large.")
        spec = EditSpec(
            prompt=prompt,
            steps=entry.steps,
            seed=_resolve_seed(seed),
            model=entry.id,
            megapixels=_megapixels(resolution),
        )
        async with self._budgeted(
            entry, f"edit · {spec.steps} steps", prompt=prompt, work=IMAGE_EDIT
        ):
            png = await self._imagegen.edit(
                spec, source_bytes, on_progress, extra_sources=list(extra_sources)
            )
        return png, spec

    async def edit(
        self,
        ctx: SessionContext,
        *,
        prompt: str,
        source_bytes: bytes,
        source_sha: str,
        resolution: str | None,
        extra_sources: Sequence[bytes] = (),
        seed: object = None,
        model: str | None = None,
        on_progress: OnProgress | None = None,
        agent_session_id: str | None = None,
    ) -> GeneratedImage:
        """Image→image: the primary source bytes (+sha) and any extra references are ALREADY
        resolved by the caller (who also enforces the MAX_EDIT_IMAGES cap). Renders within the
        co-load budget and records the edit row carrying the source sha."""
        png, spec = await self.render_edit(
            prompt=prompt,
            source_bytes=source_bytes,
            resolution=resolution,
            extra_sources=extra_sources,
            seed=seed,
            model=model,
            on_progress=on_progress,
        )
        # The edit keeps the source's aspect at the megapixel budget, so the output dims are
        # only known from the result; the row's dims drive the card's aspect.
        out_w, out_h = _png_dims(png) or (0, 0)
        return await self._store(
            ctx,
            png=png,
            kind="edit",
            model=spec.model,
            prompt=prompt,
            source_sha256=source_sha,
            width=out_w,
            height=out_h,
            steps=spec.steps,
            seed=spec.seed,
            agent_session_id=agent_session_id,
        )

    async def render_music(
        self,
        *,
        prompt: str,
        duration_s: float,
        bpm: int | None = None,
        keyscale: str | None = None,
        timesignature: str | None = None,
        seed: object = None,
        lyrics: str | None = None,
        language: str | None = None,
        model: str | None = None,
        on_progress: OnProgress | None = None,
    ) -> tuple[bytes, MusicSpec, RenderStats]:
        """One track (instrumental unless `lyrics`) within the co-load budget, without the
        store: the debug probe measures through this, so it measures exactly what the Music
        launcher does."""
        spec = _music_spec(
            prompt=prompt,
            duration_s=duration_s,
            bpm=bpm,
            keyscale=keyscale,
            timesignature=timesignature,
            seed=seed,
            lyrics=lyrics,
            language=language,
            model=model,
        )
        entry = self._require(spec.model)
        spec = dataclasses.replace(spec, steps=entry.steps)
        detail = f"{spec.duration_s:g} s at {spec.bpm} BPM, {spec.steps} steps"
        extra = length_gb(entry, spec.duration_s)
        async with self._budgeted(
            entry,
            detail,
            prompt=_music_prompt(spec.prompt, spec.lyrics),
            work=MUSIC_RENDER,
            extra_gb=extra,
        ) as stats:
            audio = await self._imagegen.generate_music(spec, on_progress)
        return audio, spec, stats

    async def render_gufo_music(
        self,
        *,
        prompt: str,
        lyrics: str | None = None,
        duration_s: float | None = None,
        bpm: int | None = None,
        keyscale: str | None = None,
        language: str | None = None,
        seed: object = None,
        score: str | None = None,
        model: str = YUE2_MODEL,
        allow_probe_only: bool = False,
        plan_only: bool = False,
        on_progress: OnProgress | None = None,
        work: str = MUSIC_RENDER,
    ) -> tuple[GufoMusicResult, GufoMusicSpec, RenderStats]:
        """One YuE2 song within the co-load budget, without the store. YuE2 takes no tempo,
        key or language: tempo and key ride in the prompt as words, as Gufo's own example
        writes them, and a language it doesn't sing is refused here, before any spend. With no
        length the model chooses, and the admission is sized for its longest song.

        A `probe_only` model (YuE2 until it is measured) renders only for a caller that says
        `allow_probe_only`: the debug probe, so the core keeps this check itself."""
        if self._gufo_music is None:
            raise RenderValidationError("YuE2's music service isn't set up on this box.")
        if not prompt.strip():
            raise RenderValidationError("prompt is required.")
        entry = self._require(model)
        if entry.backend != GUFO_BACKEND:
            raise RenderValidationError(f"model {model!r} isn't a Gufo music model.")
        if entry.probe_only and not allow_probe_only:
            raise RenderValidationError(f"{entry.label.split(' · ')[0]} isn't offered yet.")
        if duration_s is not None and not MUSIC_MIN_S <= duration_s <= YUE2_MAX_S:
            raise RenderValidationError(
                f"length must be between {MUSIC_MIN_S:g} and {YUE2_MAX_S:g} seconds."
            )
        lang = language or MUSIC_DEFAULT_LANGUAGE
        if lang not in YUE2_LANGUAGES:
            raise RenderValidationError("YuE2 sings only English (en) and Chinese (zh).")
        words = [prompt.strip()]
        if bpm is not None:
            low, high = MUSIC_BPM_RANGE
            if not low <= bpm <= high:
                raise RenderValidationError(f"bpm must be between {low} and {high}.")
            words.append(f"{bpm} BPM")
        if keyscale:
            if keyscale not in MUSIC_KEYS:
                raise RenderValidationError(
                    'key must be a root and major or minor, like "D minor".'
                )
            words.append(keyscale)
        spec = GufoMusicSpec(
            prompt=", ".join(words),
            lyrics=(lyrics or "").strip(),
            seed=_resolve_seed(seed, MUSIC_SEED_BITS),
            steps=entry.steps,
            max_duration_s=duration_s,
            score=(score or "").strip(),
            model=entry.id,
            plan_only=plan_only,
        )
        longest = duration_s if duration_s is not None else YUE2_MAX_S
        detail = f"up to {longest:g} s, {spec.steps} steps"
        async with self._budgeted(
            entry,
            detail,
            prompt=_music_prompt(spec.prompt, spec.lyrics),
            work=work,
            extra_gb=length_gb(entry, longest),
        ) as stats:
            result = await self._gufo_music.generate(spec, on_progress)
        return result, spec, stats

    async def music(
        self,
        ctx: SessionContext,
        *,
        prompt: str,
        duration_s: float | None,
        bpm: int | None = None,
        keyscale: str | None = None,
        timesignature: str | None = None,
        seed: object = None,
        lyrics: str | None = None,
        language: str | None = None,
        model: str | None = None,
        on_progress: OnProgress | None = None,
        in_library: bool = True,
        title: str = "",
        score: str | None = None,
        source_id: uuid.UUID | None = None,
        window: tuple[float, float] | None = None,
        extend_from: float | None = None,
        agent_session_id: str | None = None,
        row_id: uuid.UUID | None = None,
    ) -> GeneratedMusic:
        """Render a track and store it as one row under the caller's RLS scope. `in_library`
        False keeps a chat track out of the Music library until the owner adds it; `title` is
        the name jerv gave it (the launcher names its tracks after the render). A YuE2 model
        goes to Gufo (`_gufo_music_row`); `duration_s` is then its maximum, and None lets it
        choose. ACE-Step always takes a length: None is the launcher's default minute.

        `score` is an ABC score to render from (YuE2 only: ACE-Step plans none), and
        `source_id` the track it was edited from, kept as the new row's lineage the way a loop
        keeps its source (YUE2_MUSIC_PLAN Y3). With a `window` (start and end seconds) only
        that stretch of the new take is kept, cut into the source on bar lines (`music.splice`).
        With `extend_from` (seconds) the source is kept up to that bar and the new take, a
        longer score, from there to its own end (Y6, "make it longer").

        A model switched off in Settings is refused here, before any spend, so every caller
        (jerv's tools, the Music screen, a song's edit) sees the same switch. The debug probe
        (`render_music` / `generate` directly) is the owner's diagnostic and skips it."""
        model = await self.music_model(model)
        entry = catalog.get(model)
        gufo = entry is not None and entry.backend == GUFO_BACKEND
        if score is not None and not gufo:
            raise RenderValidationError("Only YuE2 renders from a score.")
        if score is not None and not score.strip():
            raise RenderValidationError("The score is empty.")
        if window is not None and extend_from is not None:
            raise RenderValidationError("Re-render a window or make the song longer, not both.")
        if extend_from is not None:
            if not gufo or source_id is None or score is None:
                raise RenderValidationError(
                    "Only a stored YuE2 song, rendered from its longer score, can be made longer."
                )
            if not YUE2_BEAT_CHECKED:
                raise RenderValidationError(
                    "Making a song longer waits until YuE2's beat is checked on the box."
                )
        if window is not None:
            if not gufo or source_id is None:
                raise RenderValidationError(
                    "Only a YuE2 re-render of a stored song takes a window."
                )
            if not YUE2_BEAT_CHECKED:
                raise RenderValidationError(
                    "Re-rendering part of a song waits until YuE2's beat is checked on the box."
                )
            try:
                splice.bar_window(window[0], window[1], MUSIC_DEFAULT_BPM, 4)
            except splice.SpliceError as exc:
                raise RenderValidationError(str(exc)) from exc
        if entry is not None and gufo:
            return await self._gufo_music_row(
                ctx,
                prompt=prompt,
                duration_s=duration_s,
                bpm=bpm,
                keyscale=keyscale,
                seed=seed,
                lyrics=lyrics,
                language=language,
                model=entry.id,
                on_progress=on_progress,
                in_library=in_library,
                title=title,
                score=score,
                source_id=source_id,
                window=window,
                extend_from=extend_from,
                agent_session_id=agent_session_id,
                row_id=row_id,
            )
        audio, spec, stats = await self.render_music(
            prompt=prompt,
            duration_s=MUSIC_DEFAULT_S if duration_s is None else duration_s,
            bpm=bpm,
            keyscale=keyscale,
            timesignature=timesignature,
            seed=seed,
            lyrics=lyrics,
            language=language,
            model=model,
            on_progress=on_progress,
        )
        sha = await self._blob_store.put(audio)
        async with scoped_session(self._maker, ctx) as session:
            return await self._music_repo.insert(
                session,
                blob_sha256=sha,
                media_type=MUSIC_MEDIA_TYPE,
                model=spec.model,
                prompt=spec.prompt,
                duration_s=spec.duration_s,
                bpm=spec.bpm,
                keyscale=spec.keyscale,
                timesignature=spec.timesignature,
                steps=spec.steps,
                seed=spec.seed,
                render_seconds=stats.seconds,
                lyrics=spec.lyrics,
                language=spec.language,
                in_library=in_library,
                title=title,
                # A new take of a stored song keeps its lineage for the Versions tab, ACE-Step
                # as much as YuE2 (YUE2_MUSIC_PLAN Y6).
                source_id=source_id,
                agent_session_id=agent_session_id,
                row_id=row_id,
            )

    async def _spliced(
        self,
        ctx: SessionContext,
        source_id: uuid.UUID,
        take: bytes,
        window: tuple[float, float] | None,
        extend_from: float | None = None,
    ) -> tuple[bytes, float, int, str, str, tuple[float, float] | None]:
        """The source song with the new take cut in over `window`, or carried on from
        `extend_from` to the take's end, on the source's own bar grid, the tempo, key and
        meter it keeps (the start of it is still the source), and a window as cut, widened to
        those bar lines (None for an extension, which redoes no stretch)."""
        async with scoped_session(self._maker, ctx) as session:
            source = await self._music_repo.get(session, str(source_id))
        if source is None:
            raise RenderValidationError("The song to re-render part of is gone.")
        original = await self._blob_store.get(source.blob_sha256)
        try:
            beats = splice.quarters_per_bar(source.timesignature)
            if window is not None:
                cut = await asyncio.to_thread(
                    splice.splice,
                    original,
                    take,
                    bpm=source.bpm,
                    beats_per_bar=beats,
                    start_s=window[0],
                    end_s=window[1],
                )
            else:
                cut = await asyncio.to_thread(
                    splice.extend,
                    original,
                    take,
                    bpm=source.bpm,
                    from_s=extend_from if extend_from is not None else 0.0,
                )
        except (splice.SpliceError, LoopError) as exc:
            raise RenderValidationError(str(exc)) from exc
        cut_window = (cut.start_s, cut.end_s) if window is not None else None
        return (
            cut.audio,
            cut.duration_s,
            source.bpm,
            source.keyscale,
            source.timesignature,
            cut_window,
        )

    async def _gufo_music_row(
        self,
        ctx: SessionContext,
        *,
        prompt: str,
        duration_s: float | None,
        bpm: int | None,
        keyscale: str | None,
        seed: object,
        lyrics: str | None,
        language: str | None,
        model: str,
        on_progress: OnProgress | None,
        in_library: bool,
        title: str,
        score: str | None = None,
        source_id: uuid.UUID | None = None,
        window: tuple[float, float] | None = None,
        extend_from: float | None = None,
        agent_session_id: str | None = None,
        row_id: uuid.UUID | None = None,
    ) -> GeneratedMusic:
        """A YuE2 song stored as a row. The stored tempo, key and meter are what its score's
        header says the song was written in (plan §2); with no header, the caller's tempo and
        key and the default meter (the caller never names one for YuE2). The loop cutter (Y4)
        reads its bar grid from them. The prompt is stored as the caller wrote it, so a Reuse
        folds the tempo and key in again rather than twice."""
        result, spec, stats = await self.render_gufo_music(
            prompt=prompt,
            lyrics=lyrics,
            duration_s=duration_s,
            bpm=bpm,
            keyscale=keyscale,
            language=language,
            seed=seed,
            score=score,
            model=model,
            on_progress=on_progress,
        )
        header = score_header(result.score, MUSIC_BPM_RANGE)
        audio, duration = result.audio, result.duration_s
        tempo = header.bpm or bpm or MUSIC_DEFAULT_BPM
        key = header.keyscale or keyscale or MUSIC_DEFAULT_KEY
        metre = header.timesignature or MUSIC_DEFAULT_METRE
        cut: tuple[float, float] | None = None
        if (window is not None or extend_from is not None) and source_id is not None:
            audio, duration, tempo, key, metre, cut = await self._spliced(
                ctx, source_id, result.audio, window, extend_from
            )
        sha = await self._blob_store.put(audio)
        async with scoped_session(self._maker, ctx) as session:
            return await self._music_repo.insert(
                session,
                blob_sha256=sha,
                media_type=MUSIC_MEDIA_TYPE,
                model=spec.model,
                prompt=prompt.strip(),
                duration_s=duration,
                bpm=tempo,
                keyscale=key,
                timesignature=metre,
                steps=spec.steps,
                seed=result.seed,
                render_seconds=stats.seconds,
                lyrics=spec.lyrics,
                language=language or "en",
                in_library=in_library,
                title=title,
                finish=result.finish,
                score_abc=result.score or None,
                source_id=source_id,
                window=cut,
                agent_session_id=agent_session_id,
                row_id=row_id,
            )

    async def image_model(self, kind: str, model: str | None) -> ImageModel:
        """The installed catalog entry a generate or edit request runs on, or the typed refusal.
        Public so a caller about to lend the language model can refuse a bad request before
        unloading anything for it.

        Blank is the first of the kind switched on and installed. A named model the owner switched
        off gives way to the other of its kind: the picture callers (covers, the RPG, avatars) have
        no picker to send another, and the owner turned it off, not pictures. A named model that is
        on but not installed is refused, as before, so an HD ask never quietly renders standard."""
        order = GEN_ORDER if kind == "generate" else EDIT_ORDER
        if model and model not in order:
            raise RenderValidationError(f"model {model!r} isn't an image {kind} model.")
        off = await self.models_off()
        on = [m for m in order if m not in off]
        if not on:
            raise RenderValidationError(
                f"Every image {kind} model is switched off in Settings: switch one on there."
            )
        if model and model in on:
            return self._require(model)
        picked = self._pick(on)
        return self._require(picked or on[0])

    def resolved(self, kind: str, model: str | None = None) -> str | None:
        """The model `image_model` would render a `kind` ask on, or None when it would refuse:
        for a caller that must name what it warms and checks (Dave's dream art, the RPG's
        pictures) before any render. Sync, so it reads the off set as last seen."""
        order = GEN_ORDER if kind == "generate" else EDIT_ORDER
        on = [m for m in order if m not in self._off_seen]
        if model and model in on:
            return model if self.installed(model) else None
        return self._pick(on)

    def _pick(self, on: Sequence[str]) -> str | None:
        return next((m for m in on if self.installed(m)), None)

    def _require(self, model_id: str) -> ImageModel:
        model = catalog.get(model_id)
        if model is None or not weights.is_provisioned(self._models_dir, model):
            if model is not None and (
                not model.recommended or model.id in weights.owner_removed(self._models_dir)
            ):
                # Update never fetches an opt-in model unasked, nor one the owner removed.
                name = model.label.split(" · ")[0]
                raise ModelNotInstalledError(
                    f"{name} isn't downloaded on this box yet. Download it in Settings "
                    f"(~{model.size_gb:.0f} GB)."
                )
            if model is not None and model.kind == "music":
                name = model.label.split(" · ")[0]
                raise ModelNotInstalledError(
                    f"The music model ({name}) isn't downloaded on this box yet. Run "
                    "Ops → Update, or Download image model in Settings: it fetches it "
                    f"(~{model.size_gb:.0f} GB)."
                )
            name = model.label.split(" · ")[0] if model is not None else "FLUX.2 klein"
            size = f" (~{model.size_gb:.0f} GB)" if model is not None else ""
            raise ModelNotInstalledError(
                f"The image model ({name}) isn't downloaded on this box yet. Run "
                f"Ops → Update: it downloads the image models{size}."
            )
        return model

    @contextlib.asynccontextmanager
    async def _budgeted(
        self,
        model: ImageModel,
        detail: str,
        *,
        prompt: str,
        work: str,
        extra_gb: float = 0.0,
        lock_wait_s: float | None = None,
    ) -> AsyncIterator[RenderStats]:
        """Admit one render against free memory, watch it, and schedule the unload after.
        `extra_gb` is what this render needs beyond the model's own `coload_gb`: a track's
        length cost (`length_gb`). `prompt` and `work` are what Box vitals lists it with."""
        async with self._locked(lock_wait_s, model):
            self._cancel_idle()
            released = False
            if self._warm is not None and self._warm.base_files() != model.base_files():
                # A different model warm in ComfyUI (klein before a track, or the other way):
                # this render needs none of its weights, so freeing it costs this render
                # nothing and only means a reload later. It is ComfyUI's own model; the
                # language model is never touched here.
                stage.report(f"Freeing {_name(self._warm)} to make room", before_start=True)
                await _to_completion(self._release(None, restart=True))
                await self._await_freed(model, extra_gb)
                released = True
            if model.backend != GUFO_BACKEND:
                # A YuE2 left up by a failed unload (or from before a restart) is no warm model
                # here, and an image admitted beside it would share the box with it.
                await _to_completion(self._release_gufo())
            cold = not self._warm_for(model)
            try:
                stats = await self._admit(model, extra_gb, released=released)
            except BaseException:
                # A refused (or canceled) admission must not strand a warm model with no timer,
                # at exactly the moment memory is tight: put it back on the current setting.
                await _to_completion(self._retime_warm())
                raise
            started = time.monotonic()
            breached = asyncio.Event()
            stage.report(
                f"Loading {_name(model)}" if cold else f"Starting {_name(model)}",
                before_start=True,
            )
            watcher = asyncio.create_task(self._watch(model, stats, breached, cold=cold))
            succeeded = False
            if model.backend == GUFO_BACKEND and self._gufo_music is not None:
                self._gufo_maybe_loaded = True
                # Before the render is on record: a Stop from here on reaches this song.
                self._gufo_music.arm()
            self._rendering = model
            try:
                async with (
                    box_events.span(box_events.IMAGE_RENDER, model.id, detail=detail),
                    model_calls.track(
                        model_calls.RENDER,
                        work,
                        model=model.id,
                        kind=work,
                        activity=model_calls.MUSIC
                        if work in (MUSIC_RENDER, MUSIC_SKETCH)
                        else model_calls.IMAGES,
                        prompt=prompt,
                        detail=detail,
                    ),
                ):
                    yield stats
                succeeded = True
                # The render alone, before the settle's frees and cache drops: what a track's
                # real-time factor is measured against.
                stats.seconds = round(time.monotonic() - started, 1)
            except ImageGenError as exc:
                # Once the watchdog fired, whatever ComfyUI reports (an interrupt, or a node
                # that died as memory ran out) is the floor stop, and is said as one.
                if breached.is_set():
                    raise NoRoomError(
                        f"The render was stopped: free memory fell to {stats.min_free_gb:.1f} GB, "
                        f"the {self._floor_gb:.0f} GB floor the box keeps for the language "
                        "model. Nothing was saved."
                    ) from exc
                raise
            finally:
                self._rendering = None
                watcher.cancel()
                # Run to completion, still holding the lock, whatever cancels this task: a skipped
                # cleanup strands the model with no timer, and one that outlives the lock frees
                # ComfyUI under the next render.
                await _to_completion(
                    self._settle(
                        model, stats, succeeded=succeeded, breached=breached, watcher=watcher
                    )
                )
                if not succeeded:
                    stats.seconds = round(time.monotonic() - started, 1)
                log.info(
                    "image_gen.render",
                    model=model.id,
                    seconds=stats.seconds,
                    free_before_gb=stats.free_before_gb,
                    min_free_gb=stats.min_free_gb,
                    peak_gb=stats.peak_gb,
                    coload_gb=model.coload_gb,
                    warm=self._warm is not None,
                    page_cache_dropped_gb=round(stats.page_cache_dropped_gb, 1),
                )

    @contextlib.asynccontextmanager
    async def _locked(
        self, wait_s: float | None, model: ImageModel | None = None
    ) -> AsyncIterator[None]:
        key = model.base_files() if model is not None else None
        label = _name(model) if model is not None else ""
        try:
            await self._lock.acquire(key, label=label, wait_s=wait_s, on_queue=_queued)
        except GateBusyError:
            raise RenderBusyError("The box is rendering something else.") from None
        try:
            yield
        finally:
            self._lock.release()

    def _warm_key(self) -> object | None:
        """The weights ComfyUI holds warm, for the gate to group renders that reuse them."""
        return self._warm.base_files() if self._warm is not None else None

    async def warm(self, model: str | None = None) -> bool:
        """Load `model` (a generate catalog id; blank is the standard 4B) with one throwaway
        1-step tiny render, through the same admission as any render, so it refuses when there
        is no room and never touches the language model, and leave it on the owner's keep-warm
        timer: a creature's dream asks for its picture a minute later, and the load is most of
        a cold paint. Never waits for the lock (RenderBusyError). False, doing nothing, when the
        owner keeps nothing warm: the model would be freed at once and the paint pay two loads."""
        if await self._keep_warm_s() == 0:
            return False
        await self.render_generate(
            prompt="a small blue dot",
            aspect="square",
            resolution="tiny",
            model=model,
            steps=1,
            lock_wait_s=0,
            work=IMAGE_WARM_UP,
        )
        return True

    async def _settle(
        self,
        model: ImageModel,
        stats: RenderStats,
        *,
        succeeded: bool,
        breached: asyncio.Event,
        watcher: asyncio.Task[None],
    ) -> None:
        """Under the lock, after a render: keep it warm on the owner's setting, or let it go."""
        try:
            await watcher
        except asyncio.CancelledError:
            pass
        except Exception:  # a dead watchdog must not skip the keep-warm/release below
            log.warning("image_gen.watchdog_failed", exc_info=True)
        ok = succeeded and not breached.is_set()
        self._keep_changed = False
        keep = await self._keep_warm_s() if ok else 0
        if keep != 0:
            # The load's page-cache copy goes now; the weights stay for the next one.
            await self._drop_cache(stats)
            self._warm = model
            self._arm_idle(keep)
            if self._keep_changed:
                await self._retime_warm()
            return
        if not succeeded and not breached.is_set():
            # A canceled or failed request must not leave its prompt running in ComfyUI under
            # the next render's admission reading (the watchdog sends its own interrupt).
            await self._interrupt_quietly(model)
        if model.backend == GUFO_BACKEND:
            # The watchdog's unload may have been answered by a poll still in flight, which
            # llama-swap serves by starting YuE2 again: check once more, whatever it cleared.
            self._gufo_maybe_loaded = True
        await self._release(stats)

    async def free_now(self) -> None:
        """Free a warm model at once, waiting out any render in flight: the language model a
        render borrowed the box from must find the room it gave up, not a keep-warm hold."""
        async with self._lock.hold():
            self._cancel_idle()
            warm = self._warm
            if warm is None:
                # Nothing on record, but a YuE2 process outlives a restart of this one: llama-swap's
                # own list decides, so a box ends with nothing loaded either way.
                await self._release_gufo()
                return
            before = _free_gb(self._read_memory)
            await self._release(None)
            # ComfyUI's /free only flags the unload: wait for most of the weights to show as
            # free, or the reload reads a full box and skips the model it came to put back.
            if before is None:
                return
            for _ in range(_FREED_POLLS):
                free = _free_gb(self._read_memory)
                if free is not None and free >= before + warm.vram_gb * 0.6:
                    return
                await self._sleep(_FREED_POLL_S)

    async def apply_keep_warm(self) -> None:
        """Re-time a warm model after the owner changed the keep-warm setting: 0 frees it now,
        "never" stops its timer, anything else restarts the countdown from now. A render in
        flight re-reads the setting as it ends, so this returns at once rather than wait on it
        (a Settings change must not hang for the length of a render)."""
        self._keep_changed = True
        try:
            await self._lock.acquire(wait_s=0)
        except GateBusyError:
            # A render holds or waits: it re-reads the setting as it ends.
            return
        try:
            await self._retime_warm()
        finally:
            self._lock.release()

    async def _retime_warm(self) -> None:
        """Under the lock: put a warm model on the current keep-warm setting."""
        while True:
            self._keep_changed = False
            if self._warm is None:
                return
            self._cancel_idle()
            keep = await self._keep_warm_s()
            if keep == 0:
                await self._release(None)
            else:
                self._arm_idle(keep)
            # A change saved during the read above found the lock held and only flagged it.
            if not self._keep_changed:
                return

    async def interrupt(self) -> None:
        """Stop the render in flight (the chat's Stop, and a Settings action about to free the
        box), without the lock the render holds. A YuE2 song is only told to stop: its next poll
        raises the stop, and its settle, under the lock, unloads the process. An unload from
        here could land after that song had settled warm, or on the next song. With no render
        on record ComfyUI is interrupted, as the Stop route always did; its errors reach the
        caller."""
        model = self._rendering
        if model is not None and model.backend == GUFO_BACKEND:
            if self._gufo_music is not None:
                self._gufo_music.stop()
            return
        await self._comfyui_gateway.interrupt()

    async def free_for_settings(self) -> bool:
        """A Settings action that changes what the box holds (free memory, a model's removal):
        stop any render, then free every backend, the whole of it bounded by
        `SETTINGS_FREE_WAIT_S` so the request that asked never hangs. A free still waiting on a
        render then is left to finish on its own, and its outcome is logged. True when the free
        finished within the wait."""
        deadline = asyncio.get_running_loop().time() + SETTINGS_FREE_WAIT_S
        try:
            await asyncio.wait_for(self.interrupt(), SETTINGS_FREE_WAIT_S)
        except Exception:  # ComfyUI idle or gone: the free below still runs
            log.info("image_gen.settings_interrupt_failed", exc_info=True)
        task = asyncio.ensure_future(self.free_now())
        self._background.add(task)
        task.add_done_callback(self._settings_free_done)
        # A floor, so an interrupt that used the whole wait still lets an idle core free.
        remaining = max(_SETTINGS_FREE_FLOOR_S, deadline - asyncio.get_running_loop().time())
        try:
            await asyncio.wait_for(asyncio.shield(task), remaining)
        except TimeoutError:
            log.warning("image_gen.settings_free_timed_out", wait_s=SETTINGS_FREE_WAIT_S)
            return False
        return True

    def _settings_free_done(self, task: asyncio.Task[None]) -> None:
        self._background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.warning("image_gen.settings_free_failed", error=str(task.exception()))

    async def _stop_gufo(self) -> None:
        if self._gufo_music is not None:
            self._gufo_music.stop()
        await self._release_gufo()

    async def _release_gufo(self) -> None:
        if self._gufo_memory is None or not self._gufo_maybe_loaded:
            return
        try:
            await self._gufo_memory.unload_if_running()
        except GufoMusicMemoryError as exc:
            # Still possibly up: the next release, or the next image's admission, tries again.
            log.warning("image_gen.gufo_unload_failed", error=str(exc))
            return
        self._gufo_maybe_loaded = False

    async def _interrupt_quietly(self, model: ImageModel) -> None:
        if model.backend == GUFO_BACKEND:
            await self._stop_gufo()
            return
        try:
            await self._comfyui_gateway.interrupt()
        except Exception:  # ComfyUI already gone or idle: nothing left running to stop
            log.info("image_gen.interrupt_after_failure_failed", exc_info=True)

    async def _keep_warm_s(self) -> float:
        if self._keep_warm_loader is None:
            return self._idle_unload_s
        try:
            return float(await self._keep_warm_loader())
        except Exception:  # a settings read must never fail a render that already succeeded
            log.warning("image_gen.keep_warm_unreadable", exc_info=True)
            return self._idle_unload_s

    def _arm_idle(self, keep: float) -> None:
        # "Never" arms nothing: the model stays until a failed render, Settings "free memory",
        # or a shorter keep-warm releases it.
        if keep > 0:
            # A fresh context: the render that armed it has ended, and its card must not hear
            # what the unload does minutes later.
            self._idle_task = asyncio.create_task(
                self._unload_when_idle(keep), context=contextvars.Context()
            )

    def _cancel_idle(self) -> None:
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None

    async def _unload_when_idle(self, after_s: float) -> None:
        """Unload the warm model once no render has asked for it for `after_s`."""
        await self._sleep(after_s)
        async with self._lock.hold():
            # To completion: `mark_cold` cancels this timer, and a restart cut off here would
            # let the next render in against a ComfyUI still coming back up.
            await _to_completion(self._release(None, restart=True))
            log.info("image_gen.idle_unloaded", after_s=after_s)

    async def _admit(
        self, model: ImageModel, extra_gb: float = 0.0, *, released: bool = False
    ) -> RenderStats:
        """Refuse unless free memory clears the floor by what this render still has to add:
        the full `coload_gb` from cold, or only the part beyond the weights when the same
        weights are still warm. Short of that, a stale page-cache copy of the weights is dropped
        and the reading taken again, and if still short, whatever ComfyUI and YuE2 hold is freed
        and read once more (unless `_budgeted` just released a different warm model). The SAME
        model warm is never unloaded here, even with more held beside it: unloading frees at most
        its weights, which a cold render then needs back, so it could only lose the warm model
        and still be refused. (A different warm model was already freed in `_budgeted`.)
        Where the engine maps its pool on demand, it must also clear what the ledger leaves."""
        await self._check_pause()
        free = _free_gb(self._read_memory)
        if free is not None and free - self._floor_gb < self._need_gb(model, extra_gb):
            await self._drop_cache()
            free = _free_gb(self._read_memory)
        if (
            free is not None
            and free - self._floor_gb < self._need_gb(model, extra_gb)
            and not released
            and not self._warm_for(model)
        ):
            # ComfyUI (or a YuE2) can hold memory nothing here tracks: weights from a render
            # this process never saw end well (a restart, a cut-off load), or its own caches.
            # It was 8 GB beside Gufo when a picture was refused (2026-12-19). Free it and read
            # again before refusing; it is never the language model.
            before = free
            stage.report("Freeing memory ComfyUI still holds", before_start=True)
            await _to_completion(self._release(None, restart=True))
            await self._await_freed(model, extra_gb)
            free = _free_gb(self._read_memory)
            log.info(
                "image_gen.untracked_freed", model=model.id, free_before=before, free_after=free
            )
        if free is None:
            # With no reading there is no way to keep the promise this module makes.
            raise NoRoomError("Can't read the box's free memory, so the render didn't start.")
        room = round(free - self._floor_gb, 1)
        need = self._need_gb(model, extra_gb)
        what = "this track" if model.kind == "music" else "an image"
        promised = await self._ledger_room_gb()
        if promised is not None and promised < need and promised < room:
            raise NoRoomError(
                f"Not enough memory to render beside the loaded language model: once its pool "
                f"fills it leaves {max(promised, 0.0):.1f} GB above the {self._floor_gb:.0f} GB "
                f"floor, and {what} needs about {math.ceil(need)} GB. That memory looks free "
                "now only because the model hasn't used it yet. The language model was not "
                "touched.",
                model_id=model.id,
            )
        if room < need:
            # Only a track's need depends on what was asked, so only it can say what would fit.
            shorter = (
                " A shorter track needs less." if model.kind == "music" and extra_gb > 0 else ""
            )
            raise NoRoomError(
                f"Not enough free memory to render beside the loaded language model: "
                f"{room:.1f} GB free above the {self._floor_gb:.0f} GB floor, and "
                f"{what} needs about {math.ceil(need)} GB.{shorter} The language model was not "
                "touched.",
                model_id=model.id,
            )
        return RenderStats(model=model.id, free_before_gb=free, min_free_gb=free)

    async def _check_pause(self) -> None:
        if self._render_pause is None:
            return
        try:
            reason = await self._render_pause()
        except Exception:  # noqa: BLE001 — an unreadable pause must not let the render through
            log.warning("image_gen.render_pause_unreadable", exc_info=True)
            reason = "Can't tell whether the language model is loaded, so the render didn't start."
        if reason is not None:
            raise NoRoomError(reason)

    async def _ledger_room_gb(self) -> float | None:
        if self._ledger_room is None:
            return None
        try:
            return await self._ledger_room()
        except Exception:  # noqa: BLE001 — an unreadable ledger must not let the render through
            log.warning("image_gen.ledger_room_unreadable", exc_info=True)
            raise NoRoomError(
                "Can't read what the language model has been promised, so the render didn't start."
            ) from None

    async def _await_freed(self, model: ImageModel, extra_gb: float = 0.0) -> None:
        """ComfyUI's /free only flags its worker to unload, so the weights leave a moment after
        it answers: wait briefly for the room to show before `_admit` reads it, or the render
        would be refused against weights already on their way out."""
        need = self._need_gb(model, extra_gb)
        for _ in range(_FREED_POLLS):
            free = _free_gb(self._read_memory)
            if free is not None and free - self._floor_gb >= need:
                return
            await self._sleep(_FREED_POLL_S)

    def _warm_for(self, model: ImageModel) -> bool:
        return self._warm is not None and self._warm.base_files() == model.base_files()

    def _need_gb(self, model: ImageModel, extra_gb: float = 0.0) -> float:
        warm = self._warm_for(model)
        base = max(model.coload_gb - model.vram_gb, _WARM_MIN_GB) if warm else model.coload_gb
        return base + extra_gb

    async def _watch(
        self,
        model: ImageModel,
        stats: RenderStats,
        breached: asyncio.Event,
        *,
        cold: bool = False,
    ) -> None:
        """Sample free memory, shed the weights' page-cache copy, and stop the render at the
        floor, through its own backend. Runs until canceled; an interrupt is sent once. On a
        cold load, what free memory has fallen by is how much of the weights are in so far."""
        while True:
            await self._sleep(self._watch_interval)
            await self._drop_cache(stats)
            free = _free_gb(self._read_memory)
            if free is None:
                continue
            stats.samples.append(free)
            stats.min_free_gb = min(stats.min_free_gb, free)
            if cold:
                # Never backwards: a page-cache drop gives memory back mid-load.
                loaded = min(stats.free_before_gb - stats.min_free_gb, model.vram_gb)
                stage.report_load(round(max(loaded, 0.0), 1), model.vram_gb)
            if free < self._floor_gb and not breached.is_set():
                breached.set()
                log.warning("image_gen.render_floor_breached", free_gb=free, floor=self._floor_gb)
                if model.backend == GUFO_BACKEND:
                    # Unloaded now, not at the next poll: the floor is the language model's.
                    # A poll already in flight can make llama-swap start YuE2 again; the
                    # settle's release unloads that one.
                    await self._stop_gufo()
                    continue
                with contextlib.suppress(ComfyUiGatewayError):
                    await self._comfyui_gateway.interrupt()

    async def _release(self, stats: RenderStats | None, *, restart: bool = False) -> None:
        """Free every backend's models and drop their page cache: the box ends where it began.
        Every backend, not only the warm one: `_warm` is set only by a successful render, so after
        a failed cold YuE2 render it names nothing while the process is still up. Best-effort,
        because the image (if any) is already in hand. ComfyUI's hold is checked after every free:
        inline for the callers that want the room now and can wait out a restart (`restart`),
        and in the background for the ones answering a request (a render's settle, a keep-warm
        change, a lend handing the box back), which must not wait a minute on it."""
        self._warm = None
        freed = True
        try:
            await self._comfyui_gateway.free(unload_models=True, free_memory=True)
        except ComfyUiGatewayError as exc:
            log.info("image_gen.comfyui_free_skipped", error=str(exc))
            freed = False
        await self._release_gufo()
        await self._drop_cache(stats)
        if not freed:
            return
        if restart:
            await self._restart_comfyui_if_held()
        else:
            self.restart_held_in_background()

    def restart_held_in_background(self) -> None:
        """After a free whose caller can't wait (and Settings "free memory", warm model on
        record or not): give back what ComfyUI kept once the lock is free, without holding the
        request for a restart."""
        if self._comfyui_process is None:
            return
        # A fresh context, as for the idle unload: not the card of the render that freed.
        task = asyncio.get_running_loop().create_task(
            self._restart_held_locked(), context=contextvars.Context()
        )
        self._background.add(task)
        task.add_done_callback(self._restart_check_done)

    def _restart_check_done(self, task: asyncio.Task[None]) -> None:
        self._background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.warning("image_gen.comfyui_restart_check_failed", error=str(task.exception()))

    async def _restart_held_locked(self) -> None:
        # Settle before taking the lock, so a check that finds nothing never holds it (and
        # never reads `busy` to a song cover's on-demand render) for longer than its reading.
        await self._sleep(_COMFYUI_FREE_SETTLE_S)
        async with self._lock.hold():
            # A render queued ahead of this may have left ComfyUI's model warm: that hold is
            # wanted. A warm YuE2 lives in llama-swap, so ComfyUI's hold beside it is not.
            if self._warm is not None and self._warm.backend == COMFYUI_BACKEND:
                return
            await _to_completion(self._restart_comfyui_if_held())

    async def _restart_comfyui_if_held(self) -> None:
        """Under the lock, after a free: restart ComfyUI when it still holds more than an idle
        one, in RAM or GPU memory: what a free leaves is room every later render lacks.
        A stopped ComfyUI reads as nothing held, so this never starts one."""
        if self._comfyui_process is None:
            return
        held = 0.0
        for _ in range(2):
            await self._sleep(_COMFYUI_FREE_SETTLE_S)
            try:
                reading = await self._comfyui_process.held_gb()
            except Exception:  # noqa: BLE001 — an unreadable reading leaves ComfyUI as it is
                log.warning("image_gen.comfyui_held_unreadable", exc_info=True)
                return
            if reading is None or reading < _COMFYUI_HELD_RESTART_GB:
                return
            held = reading
        log.warning("image_gen.comfyui_restarting", held_gb=round(held, 1))
        stage.report("Restarting ComfyUI to free memory", before_start=True)
        try:
            ready = await self._comfyui_process.restart()
        except Exception:  # noqa: BLE001 — the free already ran; admission reads what is left
            log.warning("image_gen.comfyui_restart_failed", exc_info=True)
            return
        log.info("image_gen.comfyui_restarted", held_gb=round(held, 1), ready=ready)

    async def _drop_cache(self, stats: RenderStats | None = None) -> None:
        if not self._models_dir:
            return
        freed = await asyncio.to_thread(local_weights.drop_image_model_page_cache, self._models_dir)
        if freed and stats is not None:
            stats.page_cache_dropped_gb += freed

    @staticmethod
    def _resolve_dims(aspect: str | None, resolution: str | None) -> tuple[int, int]:
        """The validated (w, h), or a `RenderValidationError` naming the offending axis."""
        dims = _dims(aspect, resolution)
        if dims is None:
            if (aspect or _DEFAULT_ASPECT) not in _ASPECTS:
                raise RenderValidationError(
                    "aspect must be one of: square, portrait, landscape, tall, wide."
                )
            raise RenderValidationError("resolution must be one of: tiny, small, medium, large.")
        return dims

    async def _store(
        self,
        ctx: SessionContext,
        *,
        png: bytes,
        kind: str,
        model: str,
        prompt: str,
        source_sha256: str | None,
        width: int,
        height: int,
        steps: int,
        seed: int,
        agent_session_id: str | None = None,
    ) -> GeneratedImage:
        """Put the result PNG (rule 2) and insert one immutable row on the caller's RLS-scoped
        session (rule 3). Returns the inserted row."""
        sha = await self._blob_store.put(png)
        async with scoped_session(self._maker, ctx) as session:
            return await self._repo.insert(
                session,
                blob_sha256=sha,
                kind=kind,
                model=model,
                prompt=prompt,
                source_sha256=source_sha256,
                width=width,
                height=height,
                steps=steps,
                seed=seed,
                agent_session_id=agent_session_id,
            )


class _EngineReader(Protocol):
    async def get(self) -> str: ...


class _LedgerReader(Protocol):
    async def pools(self) -> tuple[admission.Pool, admission.Pool]: ...

    async def live(self) -> list[admission.Reservation]: ...


def gufo_ledger_room(
    engine: _EngineReader, ledger: Callable[[], _LedgerReader | None]
) -> Callable[[], Awaitable[float | None]]:
    """The room the reservation ledger leaves, read only while Gufo serves. Gufo backs its
    shared pool page by page as conversations grow, so memory it has been promised reads as
    free; a render that takes it leaves the engine's next page with nowhere to come from
    (GUFO_ENGINE_PLAN §3, "ComfyUI beside a demand-mapped pool"). The other engines allocate
    their caches at load, so free memory already counts them and the ledger has no say."""

    async def room() -> float | None:
        if await engine.get() != engine_mod.GUFO:
            return None
        reader = ledger()
        if reader is None:
            return None
        host, device = await reader.pools()
        return admission.ledger_room_gb(await reader.live(), host=host, device=device)

    return room


GUFO_RENDER_PAUSED = (
    "On-box renders are paused while the Gufo engine serves: a render beside it hung the whole "
    "box on 2026-12-18 and the cause isn't confirmed yet. Unload the language model for this "
    "render (the Images and Music screens offer it when a render is refused), or switch to the "
    "Pooled engine in Ops → Engine. The language model was not touched."
)
GUFO_STILL_LOADED = (
    "The language model hasn't finished unloading, and on the Gufo engine a render waits until "
    "it has. Nothing was rendered; try again in a minute."
)


class BesideGufoWindow:
    """A short, debug-opened window in which renders run beside a loaded Gufo on a kernel WITHOUT
    the eviction fixes (on a fixed one nothing is paused, so it changes nothing). It was how
    7.3.9 was proven (2026-12-19), one watched render at a time with `GET /debug/gpu` read
    around it, and it closes on its own so a forgotten test stops admitting renders. It gates
    admission only: a render admitted inside it runs to its end. While open it lets through
    every on-box render (pictures, edits, music, probes), and does not stop a lend that ends
    from loading Gufo back under a render still running. In-process only: an api restart closes
    it."""

    MAX_MINUTES = 60

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until: float | None = None

    def open(self, minutes: int) -> None:
        if not 1 <= minutes <= self.MAX_MINUTES:
            raise ValueError(f"minutes must be 1..{self.MAX_MINUTES}")
        self._until = self._clock() + minutes * 60

    def close(self) -> None:
        self._until = None

    def remaining_s(self) -> float:
        if self._until is None:
            return 0.0
        left = self._until - self._clock()
        if left <= 0:
            self._until = None
            return 0.0
        return left


def gufo_render_pause(
    engine: _EngineReader,
    ledger: Callable[[], _LedgerReader | None],
    lent: Callable[[], bool],
    beside: BesideGufoWindow | None = None,
    kernel_fixed: Callable[[], bool] = lambda: False,
) -> Callable[[], Awaitable[str | None]]:
    """On a kernel without the GPU queue-eviction fixes, refuse every render on the Gufo engine
    that is not itself lent the model. Gufo and ComfyUI both drive the GPU through ROCm, a
    pairing the box never ran before Gufo (the other engines use Vulkan), and the first render
    beside it, on kernel 7.0, hung the box hard enough to need a power cycle (2026-12-18). On
    7.3.9 renders beside a loaded Gufo ran clean with Gufo never evicted, so the owner turned
    them on full time (2026-12-19): with `kernel_fixed` true nothing is paused, and booting an
    older kernel brings the pause back. Paused, a render runs only inside its own lend
    (`llm_lend`): another render's lend gives the model back when it ends, under whatever
    render is still running, and a merely idle model has no hold to keep it from loading. The
    ledger confirms the unload, since a row leaves only once the process is reaped."""

    async def reason() -> str | None:
        if await engine.get() != engine_mod.GUFO:
            return None
        if not lent():
            if kernel_fixed():
                # Marks each render beside Gufo, to line up with the kernel log in the soak.
                log.info("image_gen.render_beside_gufo", kernel_fixed=True)
                return None
            if beside is not None and beside.remaining_s() > 0:
                log.warning("image_gen.render_beside_gufo", remaining_s=round(beside.remaining_s()))
                return None
            return GUFO_RENDER_PAUSED
        # Lent: wait out the unload whatever the kernel, or the ledger still books Gufo's
        # pool and the render is refused as if it were still loaded.
        reader = ledger()
        if reader is None:
            return GUFO_STILL_LOADED
        for row in await reader.live():
            entry = local_catalog.get_by_served(row.served_model)
            if entry is not None and entry.engine == engine_mod.GUFO:
                return GUFO_STILL_LOADED
        return None

    return reason
