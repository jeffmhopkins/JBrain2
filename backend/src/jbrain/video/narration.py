"""Narration for a generated video (docs/plans/HTML_VIDEO_PLAN.md §4 "Mixing").

Each line is spoken by the on-box Kokoro (the `tts-stt` service's `/tts`) in the voice the
owner picked for read-aloud, the same request the panel's speech makes
(`panel_agent.tts_params`), so a video narrates in the voice the owner already hears. No LLM is
involved: the words are Jerv's, written in its own turn.

`suggest_starts` places the lines on the music: each near an even spread over the video, moved
to the nearest bar when the downbeats are trusted, else to the nearest beat, never overlapping.
"""

from __future__ import annotations

import asyncio
import struct
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
import structlog

from jbrain.audio import speech_calls
from jbrain.audio import voice_clones as vc
from jbrain.video import gesture_tags
from jbrain.video.audio_data import DOWNBEAT_TRUST

if TYPE_CHECKING:
    from jbrain.api.panel_agent import Voice

log = structlog.get_logger(__name__)

TtsFetch = Callable[[dict[str, str]], Awaitable[bytes]]
# A line's WAV and words in, its puppet mouth cues out (None when there are none to be had).
MouthFetch = Callable[[bytes, str], Awaitable[list[dict[str, Any]] | None]]

# `/api/brain/tts`'s own text cap, so a line speaks here exactly as read-aloud would speak it.
LINE_CHARS = 1000
MAX_LINES = 40
# Breathing room between one line's end and the next line's start.
MIN_GAP_S = 0.25
_TTS_TIMEOUT_S = 60.0
# Lines spoken at once: the speech service holds this many Kokoro sessions
# (`BRAIN_KOKORO_SESSIONS` in deploy/tts-stt/tts_server.py), so more would only queue there.
CONCURRENT_LINES = 3
# Rhubarb reads one clip at a time in `tts-stt`, about 0.6 s per second of speech, so lines are
# lip-read one at a time from here too: the timeout then measures one line's read, never a queue
# of them, and a dropped narration leaves no backlog on the service.
_MOUTH_TIMEOUT_S = 120.0
MOUTH_SHAPES = frozenset("ABCDEFGHX")
# A busy Parakeet queues a clip, and the letters time a gesture well enough, so a tagged line
# (Say something above all) never waits long on it.
_WORDS_TIMEOUT_S = 8.0


class NarrationError(RuntimeError):
    """The narration could not be spoken; the message is a sentence for a person."""


@dataclass(frozen=True)
class NarrationClip:
    text: str
    wav: bytes
    duration_s: float
    # Rhubarb's mouth cues for a talking puppet (docs/plans/PUPPETS_PLAN.md §1), or None.
    mouth: list[dict[str, Any]] | None = None
    # The arm gestures its tags scripted, `[{start, gesture}]` from the line's start, or None.
    gestures: list[dict[str, Any]] | None = None


def wav_duration_s(data: bytes) -> float:
    """A WAV's length from its `fmt ` and `data` chunks. The chunks are walked rather than a
    44-byte header assumed: Kokoro's layout is not guaranteed."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV")
    pos, frame_bytes, rate, size = 12, 0, 0, -1
    while pos + 8 <= len(data):
        cid = data[pos : pos + 4]
        (length,) = struct.unpack("<I", data[pos + 4 : pos + 8])
        body = data[pos + 8 : pos + 8 + length]
        if cid == b"fmt " and len(body) >= 16:
            channels, rate = struct.unpack("<HI", body[2:8])
            (block,) = struct.unpack("<H", body[12:14])
            frame_bytes = block or channels * 2
        elif cid == b"data":
            size = len(body)  # a streamed WAV may claim more than it holds
        pos += 8 + length + (length & 1)
    if size < 0 or rate <= 0 or frame_bytes <= 0:
        raise ValueError("WAV had no fmt or data chunk")
    return size // frame_bytes / rate


def _fetcher(tts_url: str) -> TtsFetch:
    base = tts_url.rstrip("/")

    async def fetch(params: dict[str, str]) -> bytes:
        started = time.monotonic()
        async with (
            speech_calls.speaking(params.get("voice", ""), params.get("text", "")) as call,
            httpx.AsyncClient(timeout=_TTS_TIMEOUT_S) as http,
        ):
            resp = await http.get(f"{base}/tts", params=params)
            if call is not None and resp.status_code != 200:
                call.failed(f"tts-stt answered {resp.status_code}")
        resp.raise_for_status()
        # The service's own phase times beside the round trip, so a slow narration says
        # whether Kokoro, the text cleanup, the voice effects or the wait for a session cost it.
        log.info(
            "narration.line_spoken",
            chars=len(params.get("text", "")),
            round_trip_ms=int((time.monotonic() - started) * 1000),
            tts_timing=resp.headers.get("x-tts-timing", ""),
        )
        return resp.content

    return fetch


def _clone_fetcher(tts_url: str, reference: tuple[bytes, str], *, npu: bool) -> TtsFetch:
    base = tts_url.rstrip("/")

    async def fetch(params: dict[str, str]) -> bytes:
        started = time.monotonic()
        resp = await vc.render_clone(base, params["text"], reference, npu=npu, params=params)
        resp.raise_for_status()
        # The timing header names a fallback to Kokoro, the one sign a line left the voice.
        log.info(
            "narration.line_spoken",
            chars=len(params.get("text", "")),
            round_trip_ms=int((time.monotonic() - started) * 1000),
            tts_timing=resp.headers.get("x-tts-timing", ""),
            voice="clone",
        )
        return resp.content

    return fetch


def _mouth_fetcher(tts_url: str) -> MouthFetch:
    base = tts_url.rstrip("/")

    async def fetch(wav: bytes, text: str) -> list[dict[str, Any]] | None:
        async with httpx.AsyncClient(timeout=_MOUTH_TIMEOUT_S) as http:
            resp = await http.post(
                f"{base}/mouth",
                params={"text": text},
                content=wav,
                headers={"Content-Type": "audio/wav"},
            )
        if resp.status_code != 200:
            log.info("narration.no_mouth", status=resp.status_code)
            return None
        return resp.json().get("cues")

    return fetch


def clean_cues(raw: object) -> list[dict[str, Any]] | None:
    """The cues as `{start, end, value}` with a known shape and a forward span, or None when
    nothing usable came back."""
    if not isinstance(raw, list):
        return None
    cues: list[dict[str, Any]] = []
    for cue in raw:
        if not isinstance(cue, dict) or cue.get("value") not in MOUTH_SHAPES:
            continue
        try:
            start, end = round(float(cue["start"]), 3), round(float(cue["end"]), 3)
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= start < end:
            cues.append({"start": start, "end": end, "value": cue["value"]})
    return cues or None


def _words_fetcher(tts_url: str) -> gesture_tags.WordsFetch:
    from jbrain import transcribe  # noqa: PLC0415 - only a line with gesture tags needs it

    client = transcribe.SttClient(transcribe.stt_url(tts_url), timeout=_WORDS_TIMEOUT_S)

    async def fetch(wav: bytes) -> gesture_tags.HeardWords:
        heard = await client.transcribe(wav, filename="line.wav", media_type="audio/wav")
        return [(w.text, w.start_ms / 1000) for w in heard.words]

    return fetch


async def _gestures_of(
    words: gesture_tags.WordsFetch | None,
    wav: bytes,
    scripted: gesture_tags.Scripted,
    duration_s: float,
) -> list[dict[str, Any]] | None:
    if not scripted.marks:
        return None
    heard = None
    if words is not None:
        # Unheard, the tags are timed by the letters: an arm a beat off is still a gesture.
        try:
            heard = await words(wav)
        except Exception as exc:  # noqa: BLE001 - never worth a lost narration
            log.info("narration.words_failed", error=type(exc).__name__)
    try:
        return gesture_tags.timed(scripted, duration_s, heard)
    except Exception as exc:  # noqa: BLE001 - a line is worth more than its arms
        log.warning("narration.gestures_failed", error=type(exc).__name__)
        return None


async def _mouth_of(mouth: MouthFetch, wav: bytes, text: str) -> list[dict[str, Any]] | None:
    # A line without cues still narrates: a puppet then babbles in time with it.
    try:
        return clean_cues(await mouth(wav, text))
    except Exception as exc:  # noqa: BLE001 - lip sync is never worth a lost narration
        log.info("narration.mouth_failed", error=type(exc).__name__)
        return None


async def synthesize(
    lines: list[str],
    *,
    voice: Voice | None,
    tts_url: str = "",
    fetch: TtsFetch | None = None,
    on_line: Callable[[], None] | None = None,
    mouth: MouthFetch | None = None,
    reference: tuple[bytes, str] | None = None,
    words: gesture_tags.WordsFetch | None = None,
) -> list[NarrationClip]:
    """Speak each line in `voice` (`panel_agent.owner_voice`; None is Kokoro's default),
    through `tts_url` (`settings.brain_tts_url`) or `fetch`, CONCURRENT_LINES at a time, the
    clips returned in the lines' order. The first failure cancels the lines still speaking.
    `on_line` is called as each line lands, so a narration spoken in the background can say
    how far it has got. Each line also gets its puppet mouth cues from `mouth` (by default the
    speech service's `/mouth` when `tts_url` is used), best effort. A cloned or designed voice
    ("qwen3-clone-<uuid>") speaks from its recording, `reference` (`voice_clones.reference_for`):
    `/tts` alone does not know it and spoke Kokoro's default voice instead (owner, 2026-12-31:
    "the puppet used a female voice"). A line's gesture tags (`gesture_tags`) are taken out
    before it is spoken, and timed to their words by `words` (by default the speech service's
    speech-to-text when `tts_url` is used)."""
    from jbrain.api import panel_agent  # noqa: PLC0415 - the api imports this module

    scripts = [gesture_tags.split(line.strip()) for line in lines]
    if not scripts:
        return []
    if len(scripts) > MAX_LINES:
        raise NarrationError(f"A video takes at most {MAX_LINES} narration lines.")
    if any(not s.text for s in scripts):
        raise NarrationError("A narration line is empty.")
    if any(len(s.text) > LINE_CHARS for s in scripts):
        raise NarrationError(f"A narration line is over {LINE_CHARS} characters.")
    clone = None
    if fetch is None:
        if not tts_url:
            raise NarrationError("This box has no speech service configured.")
        clone = vc.parse_clone_id(voice.params.get("voice", "")) if voice is not None else None
        if clone is not None:
            if reference is None:
                raise NarrationError(
                    "That voice is gone (deleted on another device); pick another one."
                )
            fetch = _clone_fetcher(tts_url, reference, npu=clone[1])
        else:
            fetch = _fetcher(tts_url)
        mouth = mouth or _mouth_fetcher(tts_url)
        words = words or _words_fetcher(tts_url)
    # Bound for the closure below, where pyright can't narrow them.
    speak, lips, hear = fetch, mouth, words
    # A cloned voice renders on Qwen3 one line at a time, and a line kept waiting past its
    # timeout there is spoken in Kokoro's default voice: so they are sent one by one.
    gate = asyncio.Semaphore(1 if clone is not None else CONCURRENT_LINES)
    lip_gate = asyncio.Semaphore(1)

    async def one(line: gesture_tags.Scripted) -> NarrationClip:
        w = line.text
        async with gate:
            wav = await speak(panel_agent.tts_params(voice, w))
        duration = round(wav_duration_s(wav), 3)
        if on_line is not None:
            on_line()

        async def lip_read() -> list[dict[str, Any]] | None:
            if lips is None:
                return None
            # Outside the speech gate, so the next line speaks while this one is lip-read.
            async with lip_gate:
                return await _mouth_of(lips, wav, w)

        # Heard for its word times while it is lip-read: both need only the WAV.
        cues, moves = await asyncio.gather(lip_read(), _gestures_of(hear, wav, line, duration))
        return NarrationClip(text=w, wav=wav, duration_s=duration, mouth=cues, gestures=moves)

    started = time.monotonic()
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(one(s)) for s in scripts]
    except* (httpx.HTTPError, ValueError) as failed:
        first = failed.exceptions[0]
        raise NarrationError(f"The speech service failed: {type(first).__name__}") from None
    except* Exception as other:
        # Anything else (a bug, not the service) surfaces bare, as it did before the group.
        raise other.exceptions[0] from None
    log.info(
        "narration.spoken",
        lines=len(scripts),
        concurrent=CONCURRENT_LINES,
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )
    return [t.result() for t in tasks]


def span_s(durations: Sequence[float]) -> float:
    """The shortest time the lines fit in, one after another with the gap between."""
    return sum(durations) + MIN_GAP_S * max(0, len(durations) - 1)


def _nearest(grid: Sequence[float], target: float, lo: float, hi: float) -> float | None:
    inside = [g for g in grid if lo <= g <= hi]
    return min(inside, key=lambda g: abs(g - target)) if inside else None


def suggest_starts(
    durations: Sequence[float],
    *,
    total_s: float,
    beats: Sequence[float],
    downbeats: Sequence[float],
    confidence: float,
) -> list[float]:
    """A start for each line, in order. Line i aims for the middle of the i-th of n equal
    slots of the video and moves to the nearest bar (when `confidence` trusts the downbeats)
    or beat that keeps it clear of the line before and inside the video. Where nothing fits
    it starts as near its aim as it can. A line starts no later than leaves the lines after it
    room, so lines that fit (`span_s` <= `total_s`) all end inside the video; lines longer
    than the video together run past its end rather than over each other."""
    if total_s <= 0:
        raise ValueError("total_s must be positive")
    if any(d < 0 for d in durations):
        raise ValueError("durations must not be negative")
    n = len(durations)
    grids = [sorted(beats)]
    if confidence >= DOWNBEAT_TRUST and downbeats:
        grids.insert(0, sorted(downbeats))
    starts: list[float] = []
    earliest = 0.0
    for i, d in enumerate(durations):
        slot = total_s / n
        target = max(0.0, i * slot + (slot - d) / 2)
        latest = max(earliest, total_s - span_s(durations[i:]))
        start = None
        for grid in grids:
            start = _nearest(grid, target, earliest, latest)
            if start is not None:
                break
        if start is None:
            start = min(max(target, earliest), latest)
        start = round(start, 3)
        starts.append(start)
        earliest = start + d + MIN_GAP_S
    return starts
