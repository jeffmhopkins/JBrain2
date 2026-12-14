"""jerv's `generate_music` and `make_loop` tools: ACE-Step 1.5 on the box, from chat
(MUSIC_GEN_PLAN.md, M5).

It drives the ONE shared render core, `image_gen.render.ImageRenderService.music` — the same
co-load budget, floor watchdog, keep-warm timer and owner-only `generated_music` row the Music
launcher uses — so a track that will not fit beside the loaded language model comes back as a
refusal the model relays, never an eviction. Nothing here talks to ComfyUI or decides memory.

`make_loop` cuts a seamless loop of whole bars from a track (one from the chat, or one it
renders first from a prompt) with the loop toolkit (`music/loop.py`, pure numpy, off the event
loop), and stores it as its own FLAC row beside the track.

The result is the `generated_music` chat card. Its data slots are the row's musical frame, and
the card fetches the bytes from the owner-only audio route by `music_id` (never a URL from the
model). Every failure is a sentence for the model, not a stack trace.
"""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.db.session import scoped_session
from jbrain.image_gen.comfyui import (
    ImageGenError,
    ImageGenInterrupted,
    ImageGenUnsupported,
    OnProgress,
)
from jbrain.image_gen.render import (
    MUSIC_BPM_RANGE,
    MUSIC_DEFAULT_BPM,
    MUSIC_DEFAULT_METRE,
    MUSIC_LANGUAGES,
    MUSIC_MAX_S,
    MUSIC_METRES,
    MUSIC_MIN_S,
    MUSIC_MODEL,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music import loop as looper
from jbrain.storage import BlobStore

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# The launcher's own caps (api/music_render.PROMPT_MAX, LYRICS_MAX). Refused rather than cut,
# so the model knows when its words would not all have reached the encoder.
_PROMPT_MAX_CHARS = 2000
_LYRICS_MAX_CHARS = 4000
_DEFAULT_SECONDS = 60.0
# The tool's plain words for the two catalog sizes; the ids stay the render core's.
_MODELS = {"standard": MUSIC_MODEL, "xl": "ace-step-1.5-xl-turbo"}
# "6" is compound 6/8 everywhere a person reads it (the launcher, the card).
_METRE_LABELS = {"2": "2/4", "3": "3/4", "4": "4/4", "6": "6/8"}
# A loop asked for with no length: sixteen bars is a scene's worth of music before it repeats.
_DEFAULT_LOOP_BARS = 16
_MAX_LOOP_BARS = 64

# Every failure the render core is documented to raise; anything else is a bug and
# propagates to the loop's own handler rather than being dressed up as a sentence.
_RENDER_ERRORS = (NoRoomError, ModelNotInstalledError, RenderValidationError, ImageGenError)


def build_music_make_handlers(
    render: ImageRenderService,
    blob_store: BlobStore,
    repo: GeneratedMusicRepo,
    maker: async_sessionmaker[AsyncSession],
) -> dict[str, ToolHandler]:
    """Wire the handlers to the shared render core (main.py builds these only when the ComfyUI
    gate built `render`, so a box without on-box generation drops both tools)."""

    async def generate_music_tool(arguments: dict, ctx: ToolContext) -> str:
        try:
            prompt = _prompt(arguments)
            seconds = _seconds(arguments)
            bpm = _bpm(arguments)
            seed = _seed(arguments)
            lyrics = _lyrics(arguments)
            language = _language(arguments)
            model = _model(arguments)
        except _Invalid as exc:
            return str(exc)
        try:
            row = await render.music(
                ctx.session,
                prompt=prompt,
                duration_s=seconds,
                bpm=bpm,
                keyscale=_key(arguments),
                timesignature=_metre(arguments),
                seed=seed,
                lyrics=lyrics,
                language=language,
                model=model,
                on_progress=_progress(ctx, seconds),
            )
        except _RENDER_ERRORS as exc:
            return _failure(exc)
        return _shown(row)

    async def make_loop_tool(arguments: dict, ctx: ToolContext) -> str:
        source_id = str(arguments.get("source_music_id") or "").strip()
        prompted = bool(str(arguments.get("prompt") or "").strip())
        if bool(source_id) == prompted:
            return (
                "make_loop needs exactly one source: source_music_id (a track from this chat) or"
                " prompt (style tags for a new track to loop), not both or neither."
            )
        try:
            bars = _bars(arguments)
            plan = _loop_render(arguments, bars) if prompted else None
        except _Invalid as exc:
            return str(exc)
        if plan is None:
            async with scoped_session(maker, ctx.session) as session:
                source = await repo.get(session, source_id)
            if source is None:
                return (
                    f"No track {source_id}. Use a music_id a generate_music or make_loop result"
                    " gave in this chat, or pass a prompt to make a new one."
                )
            if source.loop_bars is not None:
                return (
                    "That track is already a seamless loop; it repeats as it is. To make a"
                    " different loop, use the track it came from or a new prompt."
                )
        else:
            try:
                source = await render.music(
                    ctx.session,
                    prompt=plan.prompt,
                    duration_s=plan.seconds,
                    bpm=plan.bpm,
                    keyscale=_key(arguments),
                    timesignature=plan.metre,
                    seed=plan.seed,
                    model=plan.model,
                    on_progress=_progress(ctx, plan.seconds),
                )
            except _RENDER_ERRORS as exc:
                return _failure(exc)
            bars = plan.bars
        if ctx.emit_progress is not None:
            ctx.emit_progress(0, 0, None, "Cutting a seamless loop")
        try:
            audio = await blob_store.get(source.blob_sha256)
        except FileNotFoundError:
            return "That track's audio is missing from the box, so it cannot be looped."
        try:
            made, flac = await asyncio.to_thread(
                _cut, audio, source.bpm, int(source.timesignature), bars
            )
        except looper.LoopError as exc:
            if plan is None or "holds at most" not in str(exc):
                return str(exc)
            # The new track is stored either way; name it so a retry does not render again.
            return (
                f"{exc} The track it rendered is kept (music_id {source.id}): make_loop it"
                " again with source_music_id and fewer bars."
            )
        sha = await blob_store.put(flac)
        async with scoped_session(maker, ctx.session) as session:
            row = await repo.insert(
                session,
                blob_sha256=sha,
                media_type=looper.LOOP_MEDIA_TYPE,
                model=source.model,
                prompt=source.prompt,
                duration_s=round(made.seconds, 3),
                bpm=source.bpm,
                keyscale=source.keyscale,
                timesignature=source.timesignature,
                steps=source.steps,
                seed=source.seed,
                render_seconds=source.render_seconds,
                lyrics=source.lyrics,
                language=source.language,
                loop_bars=made.bars,
                source_id=source.id,
            )
        return _shown_loop(row, made.score, made.start_s)

    return {"generate_music": generate_music_tool, "make_loop": make_loop_tool}


class _Invalid(ValueError):
    """A bad argument; its message is the sentence the model gets back."""


def _bars(arguments: dict) -> int | None:
    bars = _number(arguments, "bars")
    if bars is None:
        return None
    if not bars.is_integer() or not 1 <= bars <= _MAX_LOOP_BARS:
        raise _Invalid(f"`bars` must be a whole number from 1 to {_MAX_LOOP_BARS}.")
    return int(bars)


@dataclass(frozen=True)
class _LoopRender:
    """A new track sized to hold the loop asked for, with its intro, outro and join."""

    prompt: str
    seconds: float
    bpm: int | None
    metre: str | None
    seed: int | None
    model: str | None
    bars: int


# A bar is `beats` beats of the track's BPM, read as ACE-Step's time signature input reads it:
# its "6" (6/8) counts six beats a bar. A loop cut on that reckoning still lands on bar lines
# whichever beat the model felt, so at worst a "bar" here spans two of the music's.
def _loop_seconds(bars: int, bpm: float, beats: int) -> float:
    """How long a track must be to hold `bars` of loop: the toolkit's intro and outro margins,
    the crossfade, and a bar of slack for the model ending a little early."""
    bar_s = beats * 60.0 / bpm
    crossfade_s = min(1.5, max(0.05, 60.0 / bpm))
    return (looper.HEAD_BARS + bars + looper.TAIL_BARS + 1) * bar_s + crossfade_s


def _loop_render(arguments: dict, bars: int | None) -> _LoopRender:
    prompt = _prompt(arguments)
    bpm = _bpm(arguments)
    metre = _metre(arguments)
    tempo = bpm or MUSIC_DEFAULT_BPM
    if (metre or MUSIC_DEFAULT_METRE) not in MUSIC_METRES:
        raise _Invalid("`time_signature` must be one of 2, 3, 4 or 6.")
    beats = int(metre or MUSIC_DEFAULT_METRE)
    wanted = bars or _DEFAULT_LOOP_BARS
    # At the slowest tempo and the longest bar one bar always fits (9 s a bar, 240 s a track),
    # so the default only satisfies the type checker.
    fits = max(
        (n for n in range(1, wanted + 1) if _loop_seconds(n, tempo, beats) <= MUSIC_MAX_S),
        default=1,
    )
    if bars is not None and fits < bars:
        raise _Invalid(
            f"At {tempo} BPM a track holds at most {fits} bars of loop; ask for {fits} or fewer,"
            " or raise the `bpm`."
        )
    return _LoopRender(
        prompt=prompt,
        seconds=float(math.ceil(max(MUSIC_MIN_S, _loop_seconds(fits, tempo, beats)))),
        bpm=bpm,
        metre=metre,
        seed=_seed(arguments),
        model=_model(arguments),
        bars=fits,
    )


def _cut(data: bytes, bpm: int, beats: int, bars: int | None) -> tuple[looper.Loop, bytes]:
    audio, rate = looper.decode(data)
    made = looper.make_loop(audio, rate, bpm=bpm, beats_per_bar=beats, bars=bars)
    return made, looper.encode_flac(made.audio, made.rate)


def _prompt(arguments: dict) -> str:
    prompt = str(arguments.get("prompt") or "").strip()
    if not prompt:
        raise _Invalid(
            "Give a `prompt`: comma-separated style tags (genre, mood, instruments, timbre,"
            ' production), like "ambient, sci-fi, warm analog pads, slow, spacious reverb".'
        )
    if len(prompt) > _PROMPT_MAX_CHARS:
        raise _Invalid(f"The `prompt` is too long: at most {_PROMPT_MAX_CHARS} characters.")
    return prompt


def _lyrics(arguments: dict) -> str | None:
    """The words to sing, or None for an instrumental (the core then sends [Instrumental])."""
    lyrics = str(arguments.get("lyrics") or "").strip()
    if len(lyrics) > _LYRICS_MAX_CHARS:
        raise _Invalid(f"The `lyrics` are too long: at most {_LYRICS_MAX_CHARS} characters.")
    return lyrics or None


def _language(arguments: dict) -> str | None:
    value = str(arguments.get("language") or "").strip().lower()
    if not value:
        return None
    if value not in MUSIC_LANGUAGES:
        raise _Invalid(
            "`language` must be a code ACE-Step knows, like en, es, fr, de, it, pt, ja, ko or zh."
        )
    return value


def _model(arguments: dict) -> str | None:
    value = str(arguments.get("model") or "").strip().lower()
    if not value:
        return None
    if value not in _MODELS:
        raise _Invalid("`model` must be standard or xl.")
    return _MODELS[value]


def _number(arguments: dict, name: str) -> float | None:
    raw = arguments.get(name)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise _Invalid(f"`{name}` must be a number.")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise _Invalid(f"`{name}` must be a number.") from None
    if not math.isfinite(value):
        raise _Invalid(f"`{name}` must be a number.")
    return value


def _seconds(arguments: dict) -> float:
    seconds = _number(arguments, "seconds")
    if seconds is None:
        return _DEFAULT_SECONDS
    if not MUSIC_MIN_S <= seconds <= MUSIC_MAX_S:
        raise _Invalid(f"`seconds` must be between {MUSIC_MIN_S:g} and {MUSIC_MAX_S:g}.")
    return seconds


def _bpm(arguments: dict) -> int | None:
    bpm = _number(arguments, "bpm")
    if bpm is None:
        return None
    low, high = MUSIC_BPM_RANGE
    if not low <= bpm <= high:
        raise _Invalid(f"`bpm` must be between {low} and {high}.")
    return round(bpm)


def _seed(arguments: dict) -> int | None:
    """The seed, or None for a random one. The render core bounds it to its own range and
    refuses anything outside it with a sentence. A whole float (418230.0) is accepted: some
    grammars emit integers that way."""
    raw = arguments.get("seed")
    if raw is None or raw == "":
        return None
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        raise _Invalid("`seed` must be a whole number.")
    try:
        return int(raw)
    except ValueError:
        raise _Invalid("`seed` must be a whole number.") from None


def _text(arguments: dict, name: str) -> str | None:
    value = str(arguments.get(name) or "").strip()
    return value or None


# "D minor", "d min", "Dm", "F#", "Bb major": the shapes a model writes for a key. The one-letter
# shorthand is case-sensitive on purpose: "CM" is C major and "Cm" C minor.
_KEY_RE = re.compile(r"^([A-Ga-g])\s*([#b]?)\s*((?i:major|minor|maj|min)|M|m)?$")


def _key(arguments: dict) -> str | None:
    """The key in the render core's spelling ("D minor"). A shape this cannot read passes
    through unchanged, so the core's own refusal names the accepted form."""
    value = _text(arguments, "key")
    if value is None:
        return None
    match = _KEY_RE.match(value)
    if match is None:
        return value
    root, accidental, quality = match.groups()
    minor = quality is not None and (quality == "m" or quality.lower().startswith("min"))
    return f"{root.upper()}{accidental} {'minor' if minor else 'major'}"


def _metre(arguments: dict) -> str | None:
    """The beats per bar the render core wants ("4"), from "4" or "4/4" (models write both)."""
    value = _text(arguments, "time_signature")
    return value.split("/", 1)[0].strip() if value else None


def _progress(ctx: ToolContext, seconds: float) -> OnProgress | None:
    """The sampler's step onto the chat's live status line, when streaming. A track has no
    preview frame, so the label carries the step instead."""
    emit = ctx.emit_progress
    if emit is None:
        return None

    def on_progress(step: int, total: int, _preview: bytes | None) -> None:
        emit(step, total, None, f"Composing {seconds:g} s of music, step {step} of {total}")

    return on_progress


def music_view(row: GeneratedMusic) -> ViewPayload:
    """The `generated_music` card: the row's musical frame only. No URL (invariant #9): the
    card builds the audio fetch from `music_id`."""
    return ViewPayload(
        view="generated_music",
        surface="inline",
        data={
            "music_id": str(row.id),
            "prompt": row.prompt,
            "duration_s": row.duration_s,
            "bpm": row.bpm,
            "keyscale": row.keyscale,
            "timesignature": row.timesignature,
            "seed": row.seed,
            "model": row.model,
            "render_seconds": row.render_seconds,
            "lyrics": row.lyrics,
            "language": row.language,
            "media_type": row.media_type,
            "loop_bars": row.loop_bars,
        },
    )


def _shown(row: GeneratedMusic) -> ToolOutput:
    metre = _METRE_LABELS.get(row.timesignature, row.timesignature)
    sung = f"sung in {row.language}" if row.lyrics else "instrumental"
    summary = (
        f"Track made and shown (music_id {row.id}, {row.duration_s:g} s at {row.bpm} BPM,"
        f" {row.keyscale}, {metre}, {sung}, seed {row.seed})."
        " The owner can play, loop and download it from the card, and it is in the Music"
        " screen's library. Describe it in a sentence from the prompt you gave; you cannot"
        " hear it. Do not paste a link. To vary it, call generate_music again with the same"
        " seed and a changed prompt, or a new seed for a different take."
    )
    return ToolOutput(
        summary,
        view=music_view(row),
        result_brief=f"{row.duration_s:g} s · {row.bpm} BPM",
    )


def _shown_loop(row: GeneratedMusic, score: looper.SeamScore, start_s: float) -> ToolOutput:
    metre = _METRE_LABELS.get(row.timesignature, row.timesignature)
    seam = (
        "The join scored clean."
        if score.ok
        else (
            f"The join may be audible (a {score.level_db:g} dB level step, spectral jump"
            f" {score.spectral:g}, click {score.click:g}): say so, and offer another take with a"
            " new seed, or fewer bars."
        )
    )
    summary = (
        f"Seamless loop made and shown (music_id {row.id}, {row.loop_bars} bars of {metre} at"
        f" {row.bpm} BPM, {row.duration_s:g} s, cut from {start_s:g} s into track"
        f" {row.source_id}). {seam} The card plays it on repeat; it is in the Music screen's"
        " library too. You cannot hear it: describe it from the prompt. Do not paste a link."
    )
    return ToolOutput(
        summary,
        view=music_view(row),
        result_brief=f"{row.loop_bars} bars · {'clean' if score.ok else 'check the join'}",
    )


def _failure(exc: Exception) -> str:
    if isinstance(exc, NoRoomError):
        return (
            f"{exc} Tell the owner; nothing was unloaded. They can free memory, or ask again"
            " for a shorter track or the standard model."
        )
    if isinstance(exc, ModelNotInstalledError | RenderValidationError | ImageGenUnsupported):
        return str(exc)
    if isinstance(exc, ImageGenInterrupted):
        return "The owner stopped the render. Nothing was saved."
    # The raw error can carry ComfyUI's workflow-rejection body: logged, not handed over.
    log.warning("agent.music_make_failed", error=str(exc))
    return "The music model failed on that render. Tell the owner; trying again may work."
