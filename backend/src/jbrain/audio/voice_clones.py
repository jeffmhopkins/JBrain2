"""Read-aloud voices cloned from a recording: `app.voice_clones` (migration 0433) and the render.

Qwen3-TTS Base copies a voice from a short WAV and what was said in it. The owner records or
uploads the clip in Settings → Voice; the PWA sends it as a WAV, checked here (Gufo refuses
anything but PCM16 or float32 WAV of at most 30 seconds, and refusing it at save beats every
read-aloud falling back to Kokoro). A render sends the clip and its transcript to tts-stt's
`POST /tts/clone`, which forwards them to `gufo-tts`.

A voice can also be designed: Qwen3-TTS VoiceDesign speaks DESIGN_SCRIPT in a voice it makes
from the owner's description (tts-stt's `POST /tts/design`), and that sample is saved here like
a recording. VoiceDesign invents the voice afresh on every render, so read-aloud never speaks
with it directly; Base copies the one sample the owner kept.

A cloned voice's id is `qwen3-clone-<uuid>`, beside the named Qwen3 voices' `qwen3-<speaker>`.
`qwen3-npu-clone-<uuid>` and `qwen3-npu-<speaker>` were the NPU's while it was offered; one saved
then still parses, and tts-stt speaks it on the GPU.
"""

from __future__ import annotations

import base64
import functools
import io
import re
import wave
from dataclasses import dataclass
from datetime import datetime

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.audio import levels, speech_calls
from jbrain.db.session import SessionContext, scoped_session

CLONE_PREFIX = "qwen3-clone-"
CLONE_NPU_PREFIX = "qwen3-npu-clone-"
# Every NPU voice id, named or cloned. The NPU is no longer offered; tts-stt speaks these on the
# GPU so a pick saved while it was keeps its voice.
NPU_PREFIX = "qwen3-npu-"
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_ID = re.compile(rf"^qwen3-(npu-)?clone-({UUID})$")

MAX_SECONDS = 30.0
# Under this Base has too little to copy; Gufo's own guide asks for several seconds.
MIN_SECONDS = 3.0
# What tts-stt's /tts/clone forwards (CLONE_MAX_B64 is 2 MiB of base64, about 1.57 MB): 30 s of
# 24 kHz mono PCM16 is 1.44 MB, the rate the PWA records and uploads at (29.5 s at most). Kept
# here at save so a clip the speech service would refuse on every render is never stored.
MAX_BYTES = 1_500_000
NAME_MAX = 40
TRANSCRIPT_MAX = 1000
# tts-stt's own budget for Qwen3 (20 s) plus a Kokoro fallback.
RENDER_TIMEOUT_S = 30.0


DESCRIPTION_MAX = 500
# What a designed voice says in its sample: long enough for Base to copy (about 12-18 s), and
# varied in sound and pitch, as CLONE_SCRIPT is for a recording.
DESIGN_SCRIPT = (
    "Hello there. I'll be reading your answers aloud from now on. Some days it's the weather, "
    "some days it's a long story, and now and then a question I'm still thinking about. "
    "Either way, I'm glad to help."
)
# tts-stt answers once the whole sample is rendered: a cold load (~2-3 s) and a 15 s sample at
# about 4x real time fit with room; its own 20 s bounds only Gufo's first answer.
DESIGN_TIMEOUT_S = 30.0


class DesignFailed(RuntimeError):
    """VoiceDesign made nothing usable: unreachable, not installed, or an unusable clip."""


class BadRecording(ValueError):
    """The clip is not a WAV Gufo can clone from; the message says why, for the owner."""


def parse_clone_id(voice: str) -> tuple[str, bool] | None:
    """(clone uuid, on the NPU) for a cloned voice's id, None for any other voice."""
    m = _ID.fullmatch(voice)
    return (m.group(2), m.group(1) is not None) if m else None


def clone_ids(clone_id: str) -> tuple[str, str]:
    return f"{CLONE_PREFIX}{clone_id}", f"{CLONE_NPU_PREFIX}{clone_id}"


def check_wav(data: bytes) -> float:
    """The clip's length in seconds, or BadRecording. PCM16 only: the PWA encodes every
    recording and upload to 24 kHz mono PCM16 itself, so anything else did not come from it."""
    if len(data) > MAX_BYTES:
        raise BadRecording("the recording is too large")
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate, frames = (
                w.getnchannels(),
                w.getsampwidth(),
                w.getframerate(),
                w.getnframes(),
            )
            # A header can promise more frames than the file holds; Gufo refuses a short one.
            if len(w.readframes(frames)) < frames * channels * width:
                raise BadRecording("the recording is cut short")
    except (wave.Error, EOFError) as exc:
        raise BadRecording("the recording is not a WAV file") from exc
    if width != 2 or channels not in (1, 2) or not 8000 <= rate <= 48000:
        raise BadRecording("the recording must be 16-bit PCM, mono or stereo")
    seconds = frames / rate
    if seconds < MIN_SECONDS:
        raise BadRecording(f"the recording needs at least {MIN_SECONDS:g} seconds of speech")
    if seconds > MAX_SECONDS:
        raise BadRecording(f"the recording must be at most {MAX_SECONDS:g} seconds")
    return round(seconds, 2)


@dataclass(frozen=True)
class Clone:
    id: str
    name: str
    transcript: str
    seconds: float
    created_at: datetime


_COLS = "id::text AS id, name, transcript, seconds, created_at"


def _clone(row: object) -> Clone:
    return Clone(
        id=row.id,  # type: ignore[attr-defined]
        name=row.name,  # type: ignore[attr-defined]
        transcript=row.transcript,  # type: ignore[attr-defined]
        seconds=float(row.seconds),  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
    )


class VoiceCloneRepo:
    """The owner's cloned voices. Every query runs RLS-scoped; a non-owner sees none."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def list(self, ctx: SessionContext) -> list[Clone]:
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(f"SELECT {_COLS} FROM app.voice_clones ORDER BY created_at, id")
            )
            return [_clone(r) for r in rows]

    async def add(
        self, ctx: SessionContext, name: str, transcript: str, audio: bytes, seconds: float
    ) -> Clone:
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "INSERT INTO app.voice_clones (name, transcript, audio, seconds)"
                        f" VALUES (:name, :transcript, :audio, :seconds) RETURNING {_COLS}"
                    ),
                    {"name": name, "transcript": transcript, "audio": audio, "seconds": seconds},
                )
            ).one()
            return _clone(row)

    async def reference_for(self, ctx: SessionContext, voice: str) -> tuple[bytes, str] | None:
        """The recording a voice id speaks from when it is one of the owner's cloned or designed
        voices, None for any other voice or a clone that is gone."""
        clone = parse_clone_id(voice)
        return await self.reference(ctx, clone[0]) if clone is not None else None

    async def reference(self, ctx: SessionContext, clone_id: str) -> tuple[bytes, str] | None:
        """(recording, transcript) for a render, or None when there is no such clone."""
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT audio, transcript FROM app.voice_clones"
                        " WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": clone_id},
                )
            ).first()
        return (bytes(row.audio), row.transcript) if row is not None else None

    async def update(
        self,
        ctx: SessionContext,
        clone_id: str,
        *,
        name: str | None = None,
        transcript: str | None = None,
    ) -> Clone | None:
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "UPDATE app.voice_clones SET name = COALESCE(:name, name),"
                        " transcript = COALESCE(:transcript, transcript)"
                        f" WHERE id = CAST(:id AS uuid) RETURNING {_COLS}"
                    ),
                    {"id": clone_id, "name": name, "transcript": transcript},
                )
            ).first()
            return _clone(row) if row is not None else None

    async def delete(self, ctx: SessionContext, clone_id: str) -> bool:
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text("DELETE FROM app.voice_clones WHERE id = CAST(:id AS uuid) RETURNING id"),
                    {"id": clone_id},
                )
            ).first()
            return row is not None


@functools.lru_cache(maxsize=16)
def leveled(audio: bytes) -> bytes:
    """The clip a clone speaks from, its loudness evened out (`levels.level`). Base copies the
    clip's swings, so a phone recording that drifts near and far would speak loud and soft by
    itself; leveling at render rather than at save mends the clips already kept, and the stored
    recording stays as the owner made it. Cached: every sentence of an answer sends the same
    clip."""
    try:
        return levels.level(audio)
    except (ValueError, wave.Error, EOFError):
        return audio


def clone_body(
    words: str,
    reference: tuple[bytes, str],
    *,
    npu: bool,
    params: dict[str, str],
    level: bool = True,
) -> dict[str, object]:
    """tts-stt's `/tts/clone` body: the clip (leveled, unless `level` is False) and its
    transcript, and the effects and padding `/brain/tts` takes as query strings (`lead`,
    `trail`, `pitch`, `chorus`, `robot`, `stream`), typed for JSON. `speed` is dropped: Qwen3
    speaks at one speed."""
    audio, transcript = reference
    body: dict[str, object] = {
        "text": words,
        "npu": npu,
        "reference_audio": base64.b64encode(leveled(audio) if level else audio).decode(),
        "reference_text": transcript,
    }
    for key in ("lead", "trail"):
        if key in params:
            body[key] = int(params[key])
    if "pitch" in params:
        body["pitch"] = float(params["pitch"])
    for key in ("chorus", "robot", "stream"):
        if key in params:
            body[key] = params[key] == "1"
    return body


async def render_clone(
    base: str,
    words: str,
    reference: tuple[bytes, str],
    *,
    npu: bool,
    params: dict[str, str],
    transport: httpx.AsyncBaseTransport | None = None,
    budget_s: float = RENDER_TIMEOUT_S,
) -> httpx.Response:
    """POST tts-stt's `/tts/clone` with clone_body's body. Raises httpx.HTTPError when tts-stt
    cannot be reached; any status comes back for the caller to judge."""
    body = clone_body(words, reference, npu=npu, params=params)
    async with (
        speech_calls.speaking(CLONE_PREFIX, words) as call,
        httpx.AsyncClient(timeout=budget_s, transport=transport) as client,
    ):
        resp = await client.post(f"{base}/tts/clone", json=body)
        if call is not None and resp.status_code != 200:
            call.failed(f"tts-stt answered {resp.status_code}")
        return resp


async def design_sample(
    base: str,
    description: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bytes, float]:
    """DESIGN_SCRIPT in a voice VoiceDesign makes from `description`: the WAV and its length,
    checked as a recording is, so the sample can be saved as a clone as it stands."""
    body = {"description": description, "text": DESIGN_SCRIPT}
    try:
        async with (
            speech_calls.designing(description) as call,
            httpx.AsyncClient(timeout=DESIGN_TIMEOUT_S, transport=transport) as client,
        ):
            resp = await client.post(f"{base}/tts/design", json=body)
            if resp.status_code != 200:
                call.failed(f"tts-stt answered {resp.status_code}")
    except httpx.HTTPError as exc:
        raise DesignFailed("the speech service did not answer") from exc
    if resp.status_code in (400, 413):
        raise DesignFailed("the speech service refused the request")
    if resp.status_code != 200:
        raise DesignFailed("the voice designer is not running")
    try:
        return resp.content, check_wav(resp.content)
    except BadRecording as exc:
        raise DesignFailed(f"the sample came out unusable: {exc}") from exc
