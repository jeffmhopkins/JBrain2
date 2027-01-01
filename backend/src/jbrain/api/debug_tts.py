"""`/api/debug/tts/*`: read-aloud's voices, measured from a debug token.

Read-aloud plays on the phone, so before this nothing on the debug surface could make the box
speak, and an engine such as Qwen3-TTS on the GPU or the NPU could not be timed without the
owner holding a phone (CLAUDE.md #10). The probe renders one clip through tts-stt's own `/tts`,
the path the PWA's read-aloud takes, and reports what it cost: the wall time, the clip's
length, tts-stt's per-phase timing (which engine spoke, and whether it fell back to Kokoro),
and the box's free memory before and after. Optionally Parakeet transcribes the clip, a check
of what was said when nobody can listen. Nothing is stored.

`/settings` reads and switches the owner's read-aloud voice and its effects, the same fields
and the same save as Settings → Voice, so a measured voice can be left on for the owner to hear.

`/clones` lists, adds and deletes the owner's cloned voices (jbrain.audio.voice_clones) with the
same checks as Settings, so a clone can be made from a test clip and timed on the GPU and the
NPU; the probe renders a `qwen3-clone-…` voice the way read-aloud does.
"""

from __future__ import annotations

import asyncio
import base64
import io
import time
import wave
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from jbrain import host_metrics
from jbrain.api.brain import (
    CloneIn,
    CloneOut,
    DesignOut,
    clip_from_b64,
    clone_id_or_404,
    clone_out,
    design_out,
    qwen_installed,
)
from jbrain.api.deps import DebugDep, SettingsDep
from jbrain.api.settings import SettingsPatch, VoiceSoundIn, apply_read_aloud
from jbrain.audio import levels as lv
from jbrain.audio import speech_calls
from jbrain.audio import voice_clones as vc
from jbrain.auth.owner import owner_principal_id
from jbrain.db.session import SessionContext
from jbrain.ingest.video import transcribe_audio_chunked
from jbrain.settings_store import SqlSettingsStore
from jbrain.transcribe import STT_MODEL, SttClient
from jbrain.voice_sounds import voice_sounds

router = APIRouter(prefix="/debug/tts")

# Above tts-stt's own Qwen3 budget plus a Kokoro fallback, so the probe sees its answer.
_TTS_TIMEOUT_S = 60.0
# The transcript's own bound: the clip's minute at most plus the tunnel's ~100 s edge leaves
# this, where the speech service's own timeout is the half hour a long recording may queue.
_STT_TIMEOUT_S = 30.0
# tts-stt's TTS_CHUNK_CAP: a longer text would be cut there without saying so.
_TEXT_MAX = 1000


class VoicesOut(BaseModel):
    voices: list[str]
    health: dict[str, Any]


class ProbeRequest(BaseModel):
    text: str = Field(
        default="This is how the assistant will sound when it reads your answers aloud.",
        min_length=1,
        max_length=_TEXT_MAX,
    )
    voice: str = Field(default="kokoro-af_heart", max_length=64)
    transcribe: bool = False
    # A clip is ~50 KB a second as base64; leave it out when only the numbers matter.
    include_wav: bool = False
    # Ask as read-aloud does with streaming on: a Qwen3 voice's frames as Gufo renders them, and
    # `first_audio_s` says when the first one arrived.
    stream: bool = False
    # Every render speaks a clone from its clip leveled (`voice_clones.leveled`); this speaks it
    # from the clip as recorded instead, to hear what the leveling changes. Nothing is saved.
    raw_reference: bool = False


class LevelsOut(BaseModel):
    seconds: float
    peak_db: float
    speech_db: float
    spread_db: float
    windows_db: list[float]
    clipped_pct: float


def _levels(wav: bytes) -> LevelsOut | None:
    try:
        return LevelsOut(**vars(lv.measure(wav)))
    except (ValueError, wave.Error, EOFError):
        return None


class ProbeOut(BaseModel):
    voice: str
    status: int
    seconds: float
    #: When the first audio arrived; for a clip that is not streamed, close to `seconds`.
    first_audio_s: float | None = None
    audio_s: float | None
    # tts-stt's X-TTS-Timing, parsed: `engine`, `qwen_ms` or `synth_ms`, `fallback`...
    timing: dict[str, str]
    free_before_gb: float | None
    free_after_gb: float | None
    transcript: str | None = None
    transcript_error: str | None = None
    wav_base64: str | None = None
    #: How even the clip's loudness is: numbers only, so a clone's are reported too.
    levels: LevelsOut | None = None


def _base(request: Request) -> str:
    base = getattr(request.app.state, "brain_tts_base_url", "")
    if not isinstance(base, str) or not base:
        raise HTTPException(status_code=503, detail="no speech service on this box")
    return base.rstrip("/")


def _free_gb() -> float | None:
    mem = host_metrics.read_memory_gb()
    return None if mem is None else round(mem[0] - mem[1], 1)


def _parse_timing(header: str) -> dict[str, str]:
    pairs = (part.split("=", 1) for part in header.split() if "=" in part)
    return {k: v for k, v in pairs}


_UNKNOWN_SIZE = b"\xff\xff\xff\xff"
_HEADER = 44


def _settle_wav(wav: bytes) -> bytes:
    """A streamed clip's header says "size unknown"; once it has all arrived, write the real
    sizes in, so it reads as any WAV (the length, Parakeet)."""
    if len(wav) < _HEADER or wav[4:8] != _UNKNOWN_SIZE or wav[36:40] != b"data":
        return wav
    data = len(wav) - _HEADER
    return (
        wav[:4]
        + (data + 36).to_bytes(4, "little")
        + wav[8:40]
        + data.to_bytes(4, "little")
        + wav[_HEADER:]
    )


def _wav_seconds(wav: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(wav), "rb") as w:
            return round(w.getnframes() / max(w.getframerate(), 1), 2)
    except (wave.Error, EOFError):
        return None


@router.get("/voices")
async def tts_voices(request: Request, _p: DebugDep) -> VoicesOut:
    """The voices tts-stt lists right now and its health (`qwen_tts` says whether gufo-tts
    answers)."""
    request.state.debug_detail = "tts voices"
    base = _base(request)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            voices = await client.get(f"{base}/tts/voices")
            health = await client.get(f"{base}/tts/health")
        voices.raise_for_status()
        health.raise_for_status()
        return VoicesOut(voices=voices.json().get("voices", []), health=health.json())
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise HTTPException(status_code=502, detail=f"speech service: {exc!r}") from exc


@router.post("/probe")
async def tts_probe(
    body: ProbeRequest, request: Request, settings: SettingsDep, _p: DebugDep
) -> ProbeOut:
    """One clip in `voice`, unstored, and what it cost. A Qwen3 voice that can't render comes
    back spoken by Kokoro with `timing.fallback` naming it; 502 when the service fails."""
    request.state.debug_detail = f"tts probe {body.voice}"
    base = _base(request)
    clone = vc.parse_clone_id(body.voice)
    reference = None
    if clone is not None and body.include_wav:
        # A clip of any words in a cloned voice is that person saying them: the token measures a
        # clone (timing, and Parakeet's transcript), it never takes the audio away.
        raise HTTPException(status_code=400, detail="a cloned voice's audio stays on the box")
    if clone is not None:
        ctx, _ = await _owner_store(request)
        reference = await _repo(request).reference(ctx, clone[0])
        if reference is None:
            raise HTTPException(status_code=404, detail="no such cloned voice")
    params = {"text": body.text, "voice": body.voice, "lead": "0", "trail": "0"}
    if body.stream:
        params["stream"] = "1"
    free_before = _free_gb()
    started = time.monotonic()
    first_audio: float | None = None
    try:
        async with (
            speech_calls.speaking(body.voice, body.text) as call,
            httpx.AsyncClient(timeout=_TTS_TIMEOUT_S) as client,
        ):
            if clone is not None and reference is not None:
                req = client.build_request(
                    "POST",
                    f"{base}/tts/clone",
                    json=vc.clone_body(
                        body.text,
                        reference,
                        npu=clone[1],
                        params=params,
                        level=not body.raw_reference,
                    ),
                )
            else:
                req = client.build_request("GET", f"{base}/tts", params=params)
            resp = await client.send(req, stream=True)
            try:
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    chunks.append(chunk)
                    if first_audio is None and size > _HEADER:
                        first_audio = round(time.monotonic() - started, 3)
            finally:
                await resp.aclose()
            if call is not None and resp.status_code != 200:
                call.failed(f"tts-stt answered {resp.status_code}")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"speech service: {exc!r}") from exc
    seconds = round(time.monotonic() - started, 3)
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"speech service: HTTP {resp.status_code}")
    wav = _settle_wav(b"".join(chunks))
    out = ProbeOut(
        voice=body.voice,
        status=resp.status_code,
        seconds=seconds,
        first_audio_s=first_audio,
        audio_s=_wav_seconds(wav),
        timing=_parse_timing(resp.headers.get("X-TTS-Timing", "")),
        free_before_gb=free_before,
        free_after_gb=_free_gb(),
        wav_base64=base64.b64encode(wav).decode() if body.include_wav else None,
        levels=_levels(wav),
    )
    if body.transcribe:
        if not settings.stt_url:
            out.transcript_error = "no speech-to-text on this box"
        else:
            try:
                result = await asyncio.wait_for(
                    transcribe_audio_chunked(
                        SttClient(settings.stt_url, timeout=_STT_TIMEOUT_S),
                        None,
                        STT_MODEL,
                        wav,
                        filename="tts-probe.wav",
                    ),
                    _STT_TIMEOUT_S,
                )
                out.transcript = (result or {}).get("text") or ""
            except TimeoutError:
                out.transcript_error = "transcription timed out"
            except Exception as exc:  # noqa: BLE001 - report, never sink the measurement
                out.transcript_error = repr(exc)
    return out


class VoiceSettingsOut(BaseModel):
    brain_read_aloud: bool
    brain_read_aloud_engine: str
    brain_answer_voice: str
    video_narrator_voice: str
    brain_answer_speed: float
    brain_answer_pitch: float
    brain_answer_chorus: bool
    brain_answer_robot: bool
    # Each voice's own sound by voice id, as Settings reads it.
    voice_sounds: dict[str, VoiceSoundIn] = {}


class VoiceSettingsPatch(BaseModel):
    """The read-aloud subset of Settings' patch: the same fields, bounds and meaning. An unknown
    key is a 422, as there: a typo must not read as a saved change."""

    model_config = ConfigDict(extra="forbid")

    brain_read_aloud: bool | None = None
    brain_read_aloud_engine: str | None = None
    brain_answer_voice: str | None = None
    video_narrator_voice: str | None = None
    brain_answer_speed: float | None = None
    brain_answer_pitch: float | None = None
    brain_answer_chorus: bool | None = None
    brain_answer_robot: bool | None = None
    # Voices whose sound changes; null resets one. Checked by Settings' own patch.
    voice_sounds: dict[str, dict[str, Any] | None] | None = None


async def _owner_store(request: Request) -> tuple[SessionContext, SqlSettingsStore]:
    store = getattr(request.app.state, "settings_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="settings aren't wired on this box")
    pid = await owner_principal_id(request.app.state.session_maker)
    if pid is None:
        raise HTTPException(status_code=409, detail="this box has no owner yet")
    return SessionContext(principal_id=str(pid), principal_kind="owner"), store


async def _voice_settings(ctx: SessionContext, store: SqlSettingsStore) -> VoiceSettingsOut:
    return VoiceSettingsOut(
        brain_read_aloud=await store.brain_read_aloud(ctx),
        brain_read_aloud_engine=await store.brain_read_aloud_engine(ctx),
        brain_answer_voice=await store.brain_answer_voice(ctx),
        video_narrator_voice=await store.video_narrator_voice(ctx),
        brain_answer_speed=await store.brain_answer_speed(ctx),
        brain_answer_pitch=await store.brain_answer_pitch(ctx),
        brain_answer_chorus=await store.brain_answer_chorus(ctx),
        brain_answer_robot=await store.brain_answer_robot(ctx),
        voice_sounds={
            k: VoiceSoundIn(**v.as_json()) for k, v in (await voice_sounds(store, ctx)).items()
        },
    )


@router.get("/settings")
async def tts_settings(request: Request, _p: DebugDep) -> VoiceSettingsOut:
    """The owner's read-aloud voice and effects as Settings → Voice shows them."""
    request.state.debug_detail = "tts settings"
    ctx, store = await _owner_store(request)
    return await _voice_settings(ctx, store)


@router.put("/settings")
async def set_tts_settings(
    body: VoiceSettingsPatch, request: Request, _p: DebugDep
) -> VoiceSettingsOut:
    """Switch the owner's read-aloud voice or effects. Validated by Settings' own patch (422 on
    a value it refuses) and saved by its own code, wall push included. The PWA picks the change
    up when Settings or a chat next reads it."""
    request.state.debug_detail = f"tts settings {sorted(body.model_dump(exclude_none=True))}"
    try:
        fields = body.model_dump(exclude_none=True)
        if body.voice_sounds is not None:
            # A null sound is a reset, so it must survive the dump that drops unset fields.
            fields["voice_sounds"] = body.voice_sounds
        patch = SettingsPatch.model_validate(fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    ctx, store = await _owner_store(request)
    await apply_read_aloud(ctx, patch, request, store)
    return await _voice_settings(ctx, store)


def _repo(request: Request) -> vc.VoiceCloneRepo:
    return vc.VoiceCloneRepo(request.app.state.session_maker)


@router.get("/clones")
async def tts_clones(request: Request, _p: DebugDep) -> list[CloneOut]:
    """The owner's cloned voices, with the ids the probe and `/settings` take."""
    request.state.debug_detail = "tts clones"
    ctx, _ = await _owner_store(request)
    return [clone_out(c) for c in await _repo(request).list(ctx)]


class CloneLevelsOut(BaseModel):
    clip: LevelsOut | None
    #: The same clip after `jbrain.audio.levels.level`, to see what leveling would change.
    leveled: LevelsOut | None


@router.get("/clones/{clone_id}/levels")
async def tts_clone_levels(clone_id: str, request: Request, _p: DebugDep) -> CloneLevelsOut:
    """How even a cloned voice's reference clip is, as recorded and leveled: numbers, never
    the clip."""
    request.state.debug_detail = "tts clone levels"
    ctx, _ = await _owner_store(request)
    ids = vc.parse_clone_id(f"{vc.CLONE_PREFIX}{clone_id}")
    reference = await _repo(request).reference(ctx, ids[0]) if ids is not None else None
    if reference is None:
        raise HTTPException(status_code=404, detail="no such cloned voice")
    try:
        leveled = _levels(lv.level(reference[0]))
    except (ValueError, wave.Error, EOFError):
        leveled = None
    return CloneLevelsOut(clip=_levels(reference[0]), leveled=leveled)


@router.post("/clones", status_code=201)
async def add_tts_clone(body: CloneIn, request: Request, _p: DebugDep) -> CloneOut:
    """Clone a voice from a base64 PCM16 WAV and what is said in it, checked as Settings
    checks it (422 with the reason)."""
    request.state.debug_detail = "tts clone add"
    audio, seconds = clip_from_b64(body.audio)
    name, transcript = body.name.strip(), body.transcript.strip()
    if not name or not transcript:
        raise HTTPException(status_code=422, detail="a voice needs a name and its words")
    ctx, _ = await _owner_store(request)
    return clone_out(await _repo(request).add(ctx, name, transcript, audio, seconds))


class DesignRequest(BaseModel):
    description: str = Field(min_length=1, max_length=vc.DESCRIPTION_MAX)
    #: Save the sample as a cloned voice under this name, in the same call.
    name: str | None = Field(default=None, min_length=1, max_length=vc.NAME_MAX)


class DesignResult(DesignOut):
    clone: CloneOut | None = None


@router.post("/design")
async def design_tts_voice(
    body: DesignRequest, request: Request, settings: SettingsDep, _p: DebugDep
) -> DesignResult:
    """A VoiceDesign sample for a description, as Settings → Add a voice → Describe makes it
    (503 when the designer is not installed or cannot run), saved as a clone when `name` is
    given."""
    request.state.debug_detail = "tts design"
    # Base speaks the sample once it is kept, so a design without it makes a voice nothing says.
    if not (
        qwen_installed(settings, "qwen3-tts-1.7b-design")
        and qwen_installed(settings, "qwen3-tts-1.7b-base")
    ):
        raise HTTPException(status_code=503, detail="the voice designer is not installed")
    out = await design_out(_base(request), body.description)
    made = None
    if body.name is not None and body.name.strip():
        ctx, _ = await _owner_store(request)
        audio, seconds = clip_from_b64(out.audio)
        made = clone_out(
            await _repo(request).add(ctx, body.name.strip(), out.transcript, audio, seconds)
        )
    return DesignResult(**out.model_dump(), clone=made)


@router.delete("/clones/{clone_id}", status_code=204)
async def delete_tts_clone(clone_id: str, request: Request, _p: DebugDep) -> None:
    request.state.debug_detail = f"tts clone delete {clone_id}"
    ctx, _ = await _owner_store(request)
    if not await _repo(request).delete(ctx, clone_id_or_404(clone_id)):
        raise HTTPException(status_code=404, detail="no such cloned voice")
