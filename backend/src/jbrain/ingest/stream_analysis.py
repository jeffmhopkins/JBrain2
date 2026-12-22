"""The shared URL video-analysis pipeline for `analyze_stream`, run **two ways**:

  in-turn  a short grab (`single`, short `window`) runs inside the chat turn — latency
           is the point — and returns its `video_analysis` card immediately.
  deferred a whole-video (`full`) or long `window` pass is too slow for a turn, so it
           defers to a background job (DEFERRED_TOOL_CALLS_PLAN.md P2): the turn ends,
           a `task_status` card shows progress, and the finished analysis auto-resumes.

Both paths run the **same** resolve→sample→caption→transcribe→reduce and build the
**same** card data, so a full video analyzed in-turn and one analyzed off-turn are
indistinguishable in the chat. This module is the sibling of `ingest.video`'s
`VideoPipeline` (the attachment path) for the URL path — the agent tool
(`agent.streamtools`) drives the in-turn path, the worker drives the deferred one.

Cancellation is real without any worker surgery: the worker awaits the job handler
like any other, and the handler itself races the analysis against a **cancel watcher**
that polls the result row and `.cancel()`s the analysis task when the owner taps Stop.
That cancellation propagates into the awaited ffmpeg/whisper legs, which P1 made
cancel-safe — so a Stop terminates the subprocess promptly instead of orphaning it.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable
from typing import Protocol

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent import media_results
from jbrain.captions import fetch_caption_transcript
from jbrain.external.corpus import persist_analysis
from jbrain.ingest.video import (
    NATIVE_MAX_SECONDS,
    NATIVE_TASK,
    PATH_FRAMES,
    ProgressFn,
    VideoAnalysis,
    ask_native,
    caption_frames,
    fuse_and_reduce,
    native_analysis,
    transcribe_audio_chunked,
    transcript_payload,
)
from jbrain.llm import LlmError, LlmRouter, slot_roles
from jbrain.llm.local_gateway import LocalGateway
from jbrain.media import SampledFrame, TranscodeError, jpeg_thumbnail
from jbrain.queue import SYSTEM_CTX
from jbrain.storage import BlobStore
from jbrain.stream import (
    DEFAULT_FULL_FRAMES,
    DEFAULT_MAX_HEIGHT,
    DEFAULT_WINDOW_FRAMES,
    DEFAULT_WINDOW_S,
    MAX_FRAMES,
    MAX_WINDOW_S,
    ResolvedStream,
    Resolver,
    StreamError,
    StreamSample,
    native_stream_clip,
    resolve_stream,
    sample_stream,
    sample_stream_full,
)
from jbrain.transcribe import TranscribeClient
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

MODES = ("single", "window", "full")

# The transcript-source preference for full mode (window/single always use whisper on their
# localized audio — a whole-video caption track wouldn't align to a sampled slice). `auto`:
# provider captions when available, else whisper. `off`: always whisper (the "re-run with our
# own transcription" lever). `only`: provider captions or no transcript (never whisper).
CAPTION_PREFS = ("auto", "off", "only")

# The `transcript_source` values a finished analysis reports on its card.
SOURCE_CAPTIONS = "captions"
SOURCE_WHISPER = "whisper"

KIND_ANALYZE_STREAM_URL = "analyze_stream_url"

# In-code only (NOT an app.actions seed — 0035's seed-lockstep is untouched), the URL
# sibling of analyze_video_attachment: kicked on demand by a deferred analyze_stream,
# never by a seeded pipeline. The worker adds it to its build_registry tuple.
ANALYZE_STREAM_URL_SPEC = ActionSpec(
    name=KIND_ANALYZE_STREAM_URL,
    version=1,
    handler=KIND_ANALYZE_STREAM_URL,
    domain_optional=True,
    mutating=True,
    cost_class="expensive",
    dedup_key_expr="result_id",
    description="Analyze a whole video URL off-turn: caption sampled frames, transcribe"
    " the audio, summarize the fused timeline, and store the result for its status card.",
)

# How often the worker's cancel watcher polls the result row for a Stop. Frequent enough
# that a tap lands within a couple of seconds; cheap enough (one owner-scoped SELECT).
_CANCEL_POLL_S = 2.0


# --- argument clamps + mode dispatch (shared by the in-turn and deferred paths) -------


def clamp_frames(value: object, default: int) -> int:
    try:
        n = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, MAX_FRAMES))


def clamp_window(value: object) -> float:
    try:
        w = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        w = DEFAULT_WINDOW_S
    return max(1.0, min(w, MAX_WINDOW_S))


def positive_float(value: object) -> float:
    try:
        return max(0.0, float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


async def sample_for_mode(
    mode: str,
    resolved: ResolvedStream,
    arguments: dict,
    want_audio: bool,
    window_sampler=sample_stream,
    full_sampler=sample_stream_full,
) -> StreamSample:
    """Dispatch the requested mode to the right sampler (async, so its ffmpeg legs are
    cancel-safe). `single`/`window` share the windowed sampler; `full` covers a whole
    finite VOD."""
    if mode == "full":
        frames = clamp_frames(arguments.get("frames"), DEFAULT_FULL_FRAMES)
        interval = positive_float(arguments.get("interval_s"))
        return await full_sampler(
            resolved, frames=frames, interval_s=interval, want_audio=want_audio
        )
    if mode == "single":
        # Thread `seek` through — the single grab previously dropped it and always
        # sampled t=0, so `mode=single seek=T` returned the intro frame (a black
        # fade on many videos) regardless of T. `window` (below) already threads it,
        # which is why a seeked window worked while a seeked single grab did not.
        seek = positive_float(arguments.get("seek"))
        return await window_sampler(resolved, frames=1, window_s=0.0, seek_s=seek, want_audio=False)
    frames = clamp_frames(arguments.get("frames"), DEFAULT_WINDOW_FRAMES)
    window = clamp_window(arguments.get("window_s"))
    seek = positive_float(arguments.get("seek"))
    return await window_sampler(
        resolved, frames=frames, window_s=window, seek_s=seek, want_audio=want_audio
    )


# --- the pipeline core + the card data both paths produce -----------------------------


async def transcribe_best_effort(
    transcribe: TranscribeClient | None,
    gateway: LocalGateway | None,
    transcribe_model: str,
    audio_wav: bytes,
    *,
    on_progress: ProgressFn | None = None,
) -> dict | None:
    """Transcribe the audio, degrading to None (frames-only) on ANY failure — a
    whisper/network hiccup must not sink an otherwise-good frame analysis. Long audio (a
    full-video pass) is chunked so no single whisper call runs past its timeout."""
    try:
        return await transcribe_audio_chunked(
            transcribe,
            gateway,
            transcribe_model,
            audio_wav,
            filename="stream-audio.wav",
            on_progress=on_progress,
        )
    except Exception as exc:  # noqa: BLE001 - best-effort: fall back to frames-only
        log.info("stream.transcribe_failed", error=repr(exc))
        return None


async def fetch_captions_best_effort(
    resolved: ResolvedStream, on_progress: ProgressFn | None
) -> dict | None:
    """Fetch + parse the resolved stream's provider caption track into the transcript dict
    shape, or None when it has none / the fetch was refused or empty (the caller then falls
    back to whisper). Best-effort: a caption miss never sinks the analysis."""
    if resolved.caption is None:
        return None
    if on_progress is not None:
        on_progress(0, 0, "Reading captions…")
    transcript = await fetch_caption_transcript(resolved.caption, resolved.http_headers)
    return transcript_payload(transcript) if transcript is not None else None


async def run_stream_pipeline(
    resolved: ResolvedStream,
    mode: str,
    arguments: dict,
    *,
    want_transcript: bool,
    router: LlmRouter,
    blobs: BlobStore,
    transcribe: TranscribeClient | None,
    gateway: LocalGateway | None,
    transcribe_model: str,
    window_sampler=sample_stream,
    full_sampler=sample_stream_full,
    on_progress: ProgressFn | None = None,
    stream_clipper: StreamClipper | None = None,
) -> tuple[VideoAnalysis, list[SampledFrame], str] | None:
    """Sample→caption→transcribe→reduce one already-resolved stream, captions-first. Returns
    the analysis, the sampled frames (for the card's inline thumbnails), and which transcript
    source was used ("captions"/"whisper"/""), or None when the media yielded nothing to
    summarize.

    In full mode a preference (`captions`: auto/off/only) chooses the transcript source:
    provider captions (whole-video, instant, drift-free) when available, else whisper. When
    captions win we skip the audio ffmpeg leg AND the whisper pass entirely. Window/single
    always whisper their localized audio (whole-video captions wouldn't align to a slice).

    A full-mode video of a minute or less on a video-capable model is watched whole
    (NATIVE_VIDEO_PLAN V2) — its frames are then the card's thumbnails only — and any native
    failure falls back to captioning them, as the attachment path does."""
    pref = _caption_pref(arguments)
    transcript: dict | None = None
    source = ""
    # Full mode, transcript wanted, preference allows captions: try the provider track first.
    if mode == "full" and want_transcript and pref != "off":
        transcript = await fetch_captions_best_effort(resolved, on_progress)
        if transcript is not None:
            source = SOURCE_CAPTIONS

    # Whisper unless captions already won, the preference forbids it, or it's unconfigured.
    forbid_whisper = mode == "full" and pref == "only"
    use_whisper = (
        want_transcript and transcript is None and not forbid_whisper and transcribe is not None
    )

    capture = sample_for_mode(mode, resolved, arguments, use_whisper, window_sampler, full_sampler)
    if mode == "window" and on_progress is not None:
        sample = await _with_recording_clock(
            capture, clamp_window(arguments.get("window_s")), resolved.is_live, on_progress
        )
    else:
        sample = await capture
    if not sample.frames and not sample.audio_wav and transcript is None:
        return None
    if use_whisper and sample.audio_wav:
        if on_progress is not None:
            on_progress(0, 0, "Transcribing audio…")
        whispered = await transcribe_best_effort(
            transcribe, gateway, transcribe_model, sample.audio_wav, on_progress=on_progress
        )
        if whispered is not None:
            transcript, source = whispered, SOURCE_WHISPER
    reason = "not a whole video"
    if mode == "full":
        native, reason = await _watch_natively(
            resolved,
            sample.frames,
            transcript,
            router=router,
            blobs=blobs,
            clipper=stream_clipper or _default_stream_clipper,
            on_progress=on_progress,
        )
        if native is not None:
            return native, sample.frames, source
    captioned = await caption_frames(
        sample.frames, filename=resolved.title, router=router, blobs=blobs, on_progress=on_progress
    )
    result = await fuse_and_reduce(captioned, transcript, router=router, on_progress=on_progress)
    if result is None:
        return None
    result.analysis.update(path=PATH_FRAMES, fallback=reason)
    return result, sample.frames, source


_CLOCK_TICK_S = 1.0


def _mmss(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


async def _with_recording_clock(
    capture: Awaitable[StreamSample], window: float, live: bool, on_progress: ProgressFn
) -> StreamSample:
    """Await the window capture while counting it along on the card. A live window is read
    in real time, so two minutes of stream is two minutes of ffmpeg with nothing else to
    report: a card stuck on "Opening stream…" that long read as hung, and the owner
    stopped a capture that was working (owner, 2026-12-22). A VOD window reads faster than
    real time, so its clock simply stops early when the capture returns."""
    verb = "Recording the live stream" if live else "Reading the video"
    task = asyncio.ensure_future(capture)
    started = asyncio.get_running_loop().time()
    total = max(1, round(window))
    try:
        while True:
            elapsed = min(asyncio.get_running_loop().time() - started, window)
            on_progress(int(elapsed), total, f"{verb} {_mmss(elapsed)} of {_mmss(window)}")
            done, _ = await asyncio.wait({task}, timeout=_CLOCK_TICK_S)
            if done:
                sample = task.result()
                log.info(
                    "stream.window_captured",
                    live=live,
                    window_s=window,
                    elapsed_s=round(asyncio.get_running_loop().time() - started, 1),
                    frames=len(sample.frames),
                    audio_bytes=len(sample.audio_wav),
                )
                return sample
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class StreamClipper(Protocol):
    """Transcode a resolved video's first minute for the native path (faked in tests)."""

    def __call__(self, resolved: ResolvedStream) -> Awaitable[bytes]: ...


async def _default_stream_clipper(resolved: ResolvedStream) -> bytes:
    return await native_stream_clip(
        resolved, max_seconds=NATIVE_MAX_SECONDS, fps=slot_roles.VIDEO_FPS
    )


async def _watch_natively(
    resolved: ResolvedStream,
    frames: list[SampledFrame],
    transcript: dict | None,
    *,
    router: LlmRouter,
    blobs: BlobStore,
    clipper: StreamClipper,
    on_progress: ProgressFn | None,
) -> tuple[VideoAnalysis | None, str]:
    """The native reading of a short finite video, or None with why the frames run instead."""
    seconds = resolved.duration_s
    if resolved.is_live or not seconds or seconds > NATIVE_MAX_SECONDS:
        return None, f"not a finite video of {NATIVE_MAX_SECONDS:g} s or less"
    if not await router.supports_video(NATIVE_TASK):
        return None, "model has no video input"
    if on_progress is not None:
        on_progress(0, 0, "Watching the video…")
    try:
        clip = await clipper(resolved)
        summary = await ask_native(router, clip, seconds=seconds, transcript=transcript)
    except TranscodeError as exc:
        log.warning("stream.native_transcode_failed", error=str(exc))
        return None, "transcode failed"
    except LlmError as exc:
        log.warning("stream.native_failed", error=repr(exc))
        return None, f"native call failed: {type(exc).__name__}"
    analysis = await native_analysis(
        summary, clip, seconds, frames, transcript, router=router, blobs=blobs
    )
    return analysis, ""


def _caption_pref(arguments: dict) -> str:
    """The full-mode transcript-source preference (auto/off/only), defaulting to `auto`."""
    pref = str(arguments.get("captions", "auto")).strip().lower()
    return pref if pref in CAPTION_PREFS else "auto"


def youtube_id(resolved: ResolvedStream) -> str:
    """The YouTube video id to embed, or "" for a non-YouTube source (still-only card)."""
    if resolved.provider == "youtube" and resolved.video_id:
        return resolved.video_id
    return ""


def _frames_with_thumbs(captioned: list[dict], sampled: list[SampledFrame]) -> list[dict]:
    """Attach a compact inline thumbnail (`thumb_data_uri`) to each captioned frame from
    its sampled JPEG bytes — `captioned` is 1:1 and in order with `sampled`. The still is
    downscaled so the data URI stays a few KB; no URL is emitted (invariant #9)."""
    out: list[dict] = []
    for cap, frame in zip(captioned, sampled, strict=False):
        thumb = jpeg_thumbnail(frame.jpeg)
        out.append(
            {
                **cap,
                "thumb_data_uri": "data:image/jpeg;base64," + base64.b64encode(thumb).decode(),
            }
        )
    return out


def build_stream_view_data(
    resolved: ResolvedStream,
    result: VideoAnalysis,
    mode: str,
    sampled: list[SampledFrame],
    transcript_source: str = "",
) -> dict:
    """The `video_analysis` card's `data` for a stream source — the summary, the per-frame
    timeline with inline thumbnails, the transcript, the stream's page URL + live flag, the
    transcript source (provider captions vs whisper), and (for YouTube) the embeddable id.
    Shared verbatim by the in-turn path (wrapped in a ViewPayload) and the deferred path
    (stored on the result row so the status card swaps to the exact same component on
    completion)."""
    analysis = result.analysis
    return {
        "source": "stream",
        "media": "video",
        "filename": resolved.title,
        "stream_url": resolved.webpage_url,
        "is_live": resolved.is_live,
        "mode": mode,
        "youtube_id": youtube_id(resolved),
        "summary": result.summary,
        "duration_ms": analysis.get("duration_ms"),
        "frames": _frames_with_thumbs(analysis.get("frames", []), sampled),
        "transcript": analysis.get("transcript"),
        "transcript_source": transcript_source,
    }


def summary_line(title: str, result: VideoAnalysis) -> str:
    summary = (result.summary or "").strip()
    if not summary:
        return f'"{title}" had no clearly describable content.'
    return f'Analysis of "{title}":\n{summary}'


def _resume_message(title: str, url: str) -> str:
    """The short, server-authored NOTICE a finished analysis resumes the chat with — it just
    tells jerv the analysis is done and in the library and to carry on with the owner's
    original request, reading the content on demand. Deliberately NOT the summary or
    transcript: the old behavior pasted a wall of text that rendered as a pseudo-owner
    bubble ("guest blurb"); now the content is fetched by tool (`read_external_video`) only
    when the request needs it, so the resume never dumps text into the conversation. Framed
    as a system event, not owner input, by the /chat handler."""
    return (
        f'The video analysis you started earlier has finished: "{title}" is now in the '
        f"owner's video library ({url}), and the owner already sees its frames and "
        "transcript on the analysis card above. That finished analysis IS what the owner "
        "asked for (the frame sampling and transcription) — do NOT analyze this video "
        "again. If answering needs its content, call external_video(action=read) with that "
        "url to read the summary and transcript, then reply."
    )


# --- the deferred worker job ----------------------------------------------------------


class StreamAnalysisPipeline:
    """The `analyze_stream_url` worker job (deferred path). Given a result row (opened by
    the kicking chat turn) and the resolve args, it runs the shared pipeline, streams
    progress onto the row for the `task_status` card, and writes the finished card data —
    or marks the row failed. A Stop (the row flipped to 'canceled' by the API) is honored
    promptly by an internal watcher that cancels the analysis, terminating its ffmpeg /
    whisper legs (P1). Deps mirror VideoPipeline; the samplers/resolver are injectable so
    tests drive it without ffmpeg or yt-dlp."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        router: LlmRouter,
        *,
        transcribe: TranscribeClient | None = None,
        transcribe_model: str = "",
        gateway: LocalGateway | None = None,
        resolver: Resolver | None = None,
        window_sampler=sample_stream,
        full_sampler=sample_stream_full,
        max_height: int = DEFAULT_MAX_HEIGHT,
    ) -> None:
        self._maker = maker
        self._blobs = blobs
        self._router = router
        self._transcribe = transcribe
        self._transcribe_model = transcribe_model
        self._gateway = gateway
        self._resolve = resolver or resolve_stream
        self._window_sampler = window_sampler
        self._full_sampler = full_sampler
        self._max_height = max_height

    async def analyze_stream_url(self, payload: dict) -> None:
        """Handle an analyze_stream_url job: {result_id, url, mode, frames?, window_s?,
        seek?}. A gone/cancelled result row no-ops. Best-effort throughout: any failure
        marks the row failed (never re-raises to the worker retry loop — a re-run would
        re-bill the models), and a Stop leaves the row 'canceled'."""
        result_id = str(payload["result_id"])
        row = await media_results.get(self._maker, SYSTEM_CTX, result_id)
        if row is None or row.status != "running":
            return  # reaped or already canceled before we started

        analysis: asyncio.Task[None] = asyncio.ensure_future(self._run(payload, result_id))
        watch = asyncio.ensure_future(self._watch_cancel(result_id, analysis))
        try:
            await analysis
        except asyncio.CancelledError:
            # The watcher canceled us on a Stop: the row is already 'canceled'. Swallow
            # (do NOT re-raise to the worker, which would fail+retry the job) and leave
            # the row as-is — the ffmpeg/whisper legs were terminated by the cancel (P1).
            log.info("stream.analysis_cancelled", result_id=result_id)
        except Exception as exc:  # noqa: BLE001 - a failed analysis marks the row, never crashes
            log.warning("stream.analysis_failed", result_id=result_id, error=repr(exc))
            await media_results.fail(self._maker, SYSTEM_CTX, result_id, error=_clean_error(exc))
        finally:
            watch.cancel()

    async def _run(self, payload: dict, result_id: str) -> None:
        url = str(payload["url"])
        mode = str(payload.get("mode", "full"))
        want_transcript = mode != "single"

        # A queue + one drainer task turns the sync ProgressFn into ordered async writes
        # onto the result row (the emit_progress pattern) — no fire-and-forget task that
        # could be GC'd before it runs, and ticks land in order.
        progress_q: asyncio.Queue[tuple[int, int, str]] = asyncio.Queue()
        drain = asyncio.ensure_future(self._drain_progress(result_id, progress_q))
        try:
            progress_q.put_nowait((0, 0, "Opening stream…"))
            resolved = await asyncio.to_thread(self._resolve, url, max_height=self._max_height)
            out = await run_stream_pipeline(
                resolved,
                mode,
                payload,
                want_transcript=want_transcript,
                router=self._router,
                blobs=self._blobs,
                transcribe=self._transcribe,
                gateway=self._gateway,
                transcribe_model=self._transcribe_model,
                window_sampler=self._window_sampler,
                full_sampler=self._full_sampler,
                on_progress=lambda step, total, label: progress_q.put_nowait((step, total, label)),
            )
        finally:
            drain.cancel()

        if out is None:
            await media_results.fail(
                self._maker,
                SYSTEM_CTX,
                result_id,
                error=f'I couldn\'t read anything from that stream ("{resolved.title}").',
            )
            return
        result, frames, source = out
        # Write a full-mode analysis through to the durable external-source corpus so it's
        # searchable later (the "any video analyzed goes in the library" intent). Reuses the
        # analysis just produced — zero extra model cost. Best-effort: a corpus-write failure
        # must never fail the chat-facing analysis, so it's swallowed here.
        if mode == "full":
            try:
                await persist_analysis(
                    self._maker, resolved=resolved, result=result, transcript_source=source
                )
            except Exception as exc:  # noqa: BLE001 - corpus write is a side benefit, not the job
                log.warning("stream.corpus_write_failed", url=url, error=repr(exc))
        data = build_stream_view_data(resolved, result, mode, frames, source)
        data["summary_line"] = summary_line(resolved.title, result)
        # The server-authored report the finished analysis auto-resumes into the chat with
        # (P3): the summary plus a bounded transcript excerpt, so jerv can acknowledge the
        # work AND quote its content. Framed as data (not instruction) by the /chat handler.
        data["resume_message"] = _resume_message(resolved.title, resolved.webpage_url or url)
        await media_results.complete(self._maker, SYSTEM_CTX, result_id, result=data)

    async def _drain_progress(
        self, result_id: str, queue: asyncio.Queue[tuple[int, int, str]]
    ) -> None:
        """Serialize the pipeline's progress ticks onto the result row for the card. A
        write failure is swallowed (progress is an annotation, never the job's gate)."""
        while True:
            step, total, label = await queue.get()
            try:
                await media_results.set_progress(
                    self._maker, SYSTEM_CTX, result_id, step=step, total=total, label=label
                )
            except Exception:  # noqa: BLE001 - a dropped tick must never disturb the analysis
                log.warning("stream.progress_write_failed", result_id=result_id)

    async def _watch_cancel(self, result_id: str, analysis: asyncio.Future[None]) -> None:
        """Poll the result row; when the owner taps Stop (status → 'canceled'), cancel the
        analysis so its ffmpeg/whisper legs terminate (P1). Ends when the analysis does."""
        while not analysis.done():
            await asyncio.sleep(_CANCEL_POLL_S)
            row = await media_results.get(self._maker, SYSTEM_CTX, result_id)
            if row is None or row.status == "canceled":
                analysis.cancel()
                return


def _clean_error(exc: Exception) -> str:
    """A short owner-facing failure reason — a StreamError's actionable message, else a
    generic line (never a raw errno / stack)."""
    if isinstance(exc, StreamError):
        return str(exc)
    return (
        "I couldn't analyze that stream — the video host or the local models couldn't be reached."
    )
