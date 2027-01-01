"""Authenticated proxy from the PWA to the on-box tts-stt service's Kokoro renderer
(deploy/tts-stt: GET /tts, GET /tts/voices, GET /tts/health).

The tts-stt service is UNauthenticated and LAN-only, so the PWA (which may be off
the LAN entirely) can't reach it directly — but the api can, over the internal docker
network (the same link brainevents.py already POSTs display markers on). This router
lets the read-aloud voice picker and the read-aloud audio ride the owner's authenticated
api session instead: it lists the installed voices, reports the phonemizer health, and
renders a clip on demand.

It is on-box only (api -> tts-stt), never an egress under invariant #9. The text it
forwards is the answer the OWNER asked to be read: Kokoro renders it to audio and the api
returns the audio; nothing is stored, and — unlike the wall's opt-in llm-stream — nothing
is shown on the unauthenticated display, so there is no new exposure surface.

`/brain/voice-clones` keeps the owner's cloned voices (jbrain.audio.voice_clones): a recording
and what was said in it, which a render in a `qwen3-clone-…` voice sends to tts-stt beside the
text. The recording leaves the api only for that on-box render.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import re
import sys
from collections.abc import AsyncIterator
from typing import Annotated, Any, cast

import anyio
import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from jbrain import voice_describe
from jbrain.api.deps import PrincipalDep, SettingsDep, owner_only
from jbrain.api.notes import SessionMakerDep, ctx_for
from jbrain.audio import speech_calls
from jbrain.audio import voice_clones as vc
from jbrain.auth.service import PrincipalInfo
from jbrain.config import Settings
from jbrain.image_gen import catalog, weights
from jbrain.ingest.video import transcribe_audio_chunked
from jbrain.llm import LlmRouter
from jbrain.transcribe import STT_MODEL, SttClient

log = structlog.get_logger()

# Owner-only at the router, so a route added here cannot admit a member, share or intake
# cookie by being written against bare PrincipalDep (tests/unit/test_route_auth_matrix.py).
router = APIRouter(dependencies=[Depends(owner_only)])

# The longest text we forward to a single render — mirrors the tts-stt service's own
# TTS_CHUNK_CAP; the PWA splits a reply into sentence-sized clips before calling here.
_TTS_TEXT_CAP = 1000


def apply_pronunciation(text: str, lexicon: dict[str, str]) -> str:
    """Whole-word, case-insensitive respelling from the owner's lexicon ("Titusville" -> "Tight us
    ville"). Plain text, so it fixes a word on Kokoro's misaki OR espeak path. No-op when empty."""
    if not lexicon:
        return text
    # Longest first: an alternation takes the first word that matches, so "Merritt" listed
    # before "Merritt Island" would otherwise respell only half the name.
    words = sorted(lexicon, key=len, reverse=True)
    # Lookarounds, not \b: a word that ends in a symbol ("C++") still matches, the same rule the
    # device applies for the phone's own voice (frontend agent/pronounce.ts).
    alternation = "|".join(re.escape(w) for w in words)
    pattern = re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.IGNORECASE)
    lower = {w.lower(): s for w, s in lexicon.items()}
    return pattern.sub(lambda m: lower.get(m.group(0).lower(), m.group(0)), text)


def _brain_base(request: Request) -> str:
    """The `tts-stt` Kokoro TTS base URL for this app, or "" when it isn't configured (the
    proxy then 503s). Set at startup from JBRAIN_BRAIN_TTS_URL, so read-aloud + the voice
    picker reach the on-box renderer without touching an unauthenticated service directly."""
    base = getattr(request.app.state, "brain_tts_base_url", "")
    return base if isinstance(base, str) else ""


def _clones(maker: SessionMakerDep) -> vc.VoiceCloneRepo:
    return vc.VoiceCloneRepo(maker)


ClonesDep = Annotated[vc.VoiceCloneRepo, Depends(_clones)]


def qwen_installed(settings: Settings, model_id: str) -> bool:
    """Whether a Qwen3-TTS model's weights are whole on this box. `gufo-tts` runs while either
    model is, and llama-swap lists both, so the service answering says nothing of which."""
    model = catalog.get(model_id)
    return model is not None and weights.is_provisioned(settings.comfyui_models_dir, model)


async def voice_roster(
    request: Request, settings: Settings, clones: vc.VoiceCloneRepo, principal: PrincipalInfo
) -> dict[str, Any]:
    """The installed voice ids ("kokoro-<voice>", and "qwen3-…" while Qwen3-TTS answers),
    from the tts-stt service's GET /tts/voices. While Qwen3 answers, the named speakers stay
    only if their model is installed, and with Base installed `clones` is true and the owner's
    cloned voices follow, with `names` giving each its label. The NPU ids are never listed (owner,
    2026-12-31: the NPU needs the IOMMU on, which slows the chat model); one saved earlier still
    speaks, on the GPU (tts-stt). HTTPException 503
    when the service is unconfigured or unreachable. Shared with the puppets' Voice picker."""
    base = _brain_base(request)
    if not base:
        raise HTTPException(status_code=503, detail="tts service not configured")
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base}/tts/voices")
        if resp.status_code != 200:
            raise HTTPException(status_code=503, detail="tts service unavailable")
        body = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="tts service unreachable") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=503, detail="tts service unavailable")
    voices = body.get("voices")
    if isinstance(voices, list):
        voices[:] = [v for v in voices if not str(v).startswith(vc.NPU_PREFIX)]
    if isinstance(voices, list) and any(str(v).startswith("qwen3-") for v in voices):
        if not qwen_installed(settings, "qwen3-tts-1.7b"):
            voices[:] = [v for v in voices if not str(v).startswith("qwen3-")]
        body["clones"] = qwen_installed(settings, "qwen3-tts-1.7b-base")
        # Designing makes a sample Base speaks in, so it is offered only beside Base.
        body["design"] = body["clones"] and qwen_installed(settings, "qwen3-tts-1.7b-design")
        names: dict[str, str] = {}
        if body["clones"]:
            mine = await clones.list(ctx_for(principal))
            for clone in mine:
                gpu, npu = vc.clone_ids(clone.id)
                voices.append(gpu)
                # Named, though not listed, so a pick saved on the NPU still shows its name.
                names[gpu] = names[npu] = clone.name
        body["names"] = names
    return body


@router.get("/brain/voices")
async def brain_voices(
    principal: PrincipalDep, request: Request, settings: SettingsDep, clones: ClonesDep
) -> JSONResponse:
    """`voice_roster` as `{"voices": [...]}`; 503 so the picker can fall back to "no voices"
    (and read-aloud to the device voice)."""
    return JSONResponse(await voice_roster(request, settings, clones, principal))


@router.get("/brain/tts/health")
async def brain_tts_health(principal: PrincipalDep, request: Request) -> JSONResponse:
    """Which phonemizer the on-box Kokoro is ACTUALLY using, proxied from the tts-stt service's
    GET /tts/health as `{"kokoro_available": bool, "g2p": "misaki"|"espeak"|"unavailable", ...}`.
    `g2p == "espeak"` means Kokoro fell back off misaki (a silent, stderr-only degrade), so the
    KOKORO_LEXICON pronunciation overrides are inert and seeded words like "Titusville"
    mispronounce again — the Settings panel shows this instead of it needing an SSH log grep. The
    first call pre-warms misaki (a one-time multi-second spaCy load), hence the generous timeout.
    503 when the service is unconfigured/unreachable so the panel can show "unknown"."""
    base = _brain_base(request)
    if not base:
        raise HTTPException(status_code=503, detail="tts service not configured")
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(f"{base}/tts/health")
        if resp.status_code != 200:
            raise HTTPException(status_code=503, detail="tts service unavailable")
        return JSONResponse(resp.json())
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="tts service unreachable") from exc


@router.get("/brain/tts")
async def brain_tts(
    principal: PrincipalDep,
    request: Request,
    clones: ClonesDep,
    text: str = "",
    voice: str = "",
    lead: int | None = None,
    speed: float | None = None,
    trail: int | None = None,
    pitch: float | None = None,
    chorus: bool | None = None,
    robot: bool | None = None,
    stream: bool = False,
) -> Response:
    """Render `text` to a WAV in `voice` (a voice id from /brain/voices) via the on-box
    Kokoro and return the audio. The PWA read-aloud and the Settings "play sample" button
    both call this. Text is bounded; `lead` (silence pad, ms) and the pacing/effect controls
    `speed`/`trail` (ms)/`pitch` (semitones)/`chorus`/`robot` are clamped and passed through so a
    multi-clip reply plays gaplessly and the owner's chosen voice effects reach the box.
    `stream` relays a Qwen3 voice's audio as the box renders it, so playback can start on the
    first words; any other voice still comes back as one whole WAV, through the same relay."""
    base = _brain_base(request)
    if not base:
        raise HTTPException(status_code=503, detail="tts service not configured")
    clipped = text[:_TTS_TEXT_CAP]
    if not clipped.strip():
        raise HTTPException(status_code=400, detail="no text")
    # Apply the owner's respelling lexicon here (the api holds the principal + DB; the box is
    # DB-free). A plain whole-word text substitution — engine-agnostic, so a fixed word is right on
    # the misaki OR espeak path — done before forwarding so the box renders the respelled text.
    # Best-effort: a settings-read hiccup must never fail read-aloud, only skip the respelling.
    store = getattr(request.app.state, "settings_store", None)
    if store is not None:
        try:
            lexicon = await store.pronunciation_lexicon(ctx_for(principal))
            clipped = apply_pronunciation(clipped, lexicon)
        except Exception as exc:  # noqa: BLE001 — respelling is a nicety, never a render blocker
            log.warning("brain_tts.lexicon_unavailable", error=str(exc))
    clone = vc.parse_clone_id(voice)
    if clone is not None:
        effects = _effects(lead, trail, pitch, chorus, robot)
        if stream:
            effects["stream"] = "1"
        return await _clone_tts(request, principal, clones, clipped, clone, effects)
    params: dict[str, str] = {"text": clipped, "voice": voice}
    if speed is not None:
        params["speed"] = str(max(0.5, min(2.0, speed)))
    params.update(_effects(lead, trail, pitch, chorus, robot))
    if stream:
        params["stream"] = "1"
        return await relay_audio(voice, "GET", f"{base}/tts", params=params, words=clipped)
    try:
        async with (
            speech_calls.speaking(voice, clipped) as call,
            httpx.AsyncClient(timeout=30.0) as client,
        ):
            resp = await client.get(f"{base}/tts", params=params)
            if call is not None and resp.status_code != 200:
                call.failed(f"tts-stt answered {resp.status_code}")
    except httpx.HTTPError as exc:
        # A silent failure here makes the PWA fall back to the device's native voice, so
        # log the reason — pair with the box's own `[tts]` line to place the failure.
        log.warning("brain_tts.unreachable", voice=voice, error=str(exc))
        raise HTTPException(status_code=503, detail="tts service unreachable") from exc
    if resp.status_code != 200:
        log.warning("brain_tts.upstream_failed", voice=voice, status=resp.status_code)
        raise HTTPException(status_code=502, detail="tts failed")
    return Response(
        content=resp.content,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store"},
    )


def _effects(
    lead: int | None,
    trail: int | None,
    pitch: float | None,
    chorus: bool | None,
    robot: bool | None,
) -> dict[str, str]:
    params: dict[str, str] = {}
    if lead is not None:
        params["lead"] = str(max(0, min(2000, lead)))
    if trail is not None:
        params["trail"] = str(max(0, min(3000, trail)))
    if pitch is not None:
        params["pitch"] = str(max(-12.0, min(12.0, pitch)))
    if chorus is not None:
        params["chorus"] = "1" if chorus else "0"
    if robot is not None:
        params["robot"] = "1" if robot else "0"
    return params


async def _clone_tts(
    request: Request,
    principal: PrincipalInfo,
    clones: vc.VoiceCloneRepo,
    words: str,
    clone: tuple[str, bool],
    effects: dict[str, str],
) -> Response:
    """A clip in one of the owner's cloned voices. A clone that is gone (deleted on another
    device) is a 404, so the PWA falls back as it does for any failed clip."""
    clone_id, npu = clone
    reference = await clones.reference(ctx_for(principal), clone_id)
    if reference is None:
        raise HTTPException(status_code=404, detail="no such voice")
    if effects.get("stream") == "1":
        body = vc.clone_body(words, reference, npu=npu, params=effects)
        return await relay_audio(
            "clone", "POST", f"{_brain_base(request)}/tts/clone", json_body=body, words=words
        )
    try:
        resp = await vc.render_clone(
            _brain_base(request),
            words,
            reference,
            npu=npu,
            params=effects,
        )
    except httpx.HTTPError as exc:
        log.warning("brain_tts.unreachable", voice="clone", error=str(exc))
        raise HTTPException(status_code=503, detail="tts service unreachable") from exc
    if resp.status_code != 200:
        log.warning("brain_tts.upstream_failed", voice="clone", status=resp.status_code)
        raise HTTPException(status_code=502, detail="tts failed")
    return Response(
        content=resp.content,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-TTS-Timing": resp.headers.get("X-TTS-Timing", "")},
    )


async def relay_audio(
    voice: str,
    method: str,
    url: str,
    *,
    params: dict[str, str] | None = None,
    json_body: dict[str, object] | None = None,
    words: str = "",
) -> Response:
    """tts-stt's answer relayed as it arrives: a streamed Qwen3 render's frames reach the player
    while the box is still writing the rest. The status is judged before any audio is sent, so a
    failed start is still a 503 or 502 the PWA falls back on. A Qwen3 clip is on Box vitals
    (`speech_calls`) from the request until the relay closes."""
    # The read timeout is per chunk: a render that stalls this long between frames is dead.
    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0))
    listed = contextlib.AsyncExitStack()
    call = await listed.enter_async_context(
        speech_calls.speaking(vc.CLONE_PREFIX if voice == "clone" else voice, words)
    )
    try:
        upstream = await client.send(
            client.build_request(method, url, params=params, json=json_body), stream=True
        )
    except httpx.HTTPError as exc:
        await client.aclose()
        if call is not None:
            call.failed(type(exc).__name__)
        await listed.aclose()
        log.warning("brain_tts.unreachable", voice=voice, error=type(exc).__name__)
        raise HTTPException(status_code=503, detail="tts service unreachable") from exc
    except BaseException:
        # Canceled while waiting on the first frames (the player skipped): free the client.
        with anyio.CancelScope(shield=True):
            await client.aclose()
            await listed.__aexit__(*sys.exc_info())
        raise
    if upstream.status_code != 200:
        await upstream.aclose()
        await client.aclose()
        if call is not None:
            call.failed(f"tts-stt answered {upstream.status_code}")
        await listed.aclose()
        log.warning("brain_tts.upstream_failed", voice=voice, status=upstream.status_code)
        raise HTTPException(status_code=502, detail="tts failed")

    async def close() -> None:
        # Shielded: a canceled request still closes, so tts-stt stops rendering for nobody.
        with anyio.CancelScope(shield=True):
            await upstream.aclose()
            await client.aclose()
            await listed.aclose()

    async def frames() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        except httpx.HTTPError as exc:
            # Headers are sent: the clip just ends where the box stopped.
            log.warning("brain_tts.stream_cut", voice=voice, error=type(exc).__name__)
            if call is not None:
                call.failed(type(exc).__name__)
        finally:
            await close()

    # The background close covers a response whose body never started; closing twice is a no-op.
    return StreamingResponse(
        frames(),
        media_type="audio/wav",
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Timing": upstream.headers.get("X-TTS-Timing", ""),
        },
        background=BackgroundTask(close),
    )


# ---- cloned voices ---------------------------------------------------------------------------

# base64 of the largest clip the table holds, with room for the padding.
_AUDIO_B64_MAX = (vc.MAX_BYTES * 4) // 3 + 8
# Parakeet's own bound for one short clip; the owner can type the words if it times out.
_STT_TIMEOUT_S = 30.0


class CloneOut(BaseModel):
    id: str
    name: str
    transcript: str
    seconds: float
    created_at: str
    #: The voice ids read-aloud takes for it: GPU, NPU.
    voice: str
    voice_npu: str


def clone_out(clone: vc.Clone) -> CloneOut:
    gpu, npu = vc.clone_ids(clone.id)
    return CloneOut(
        id=clone.id,
        name=clone.name,
        transcript=clone.transcript,
        seconds=clone.seconds,
        created_at=clone.created_at.isoformat(),
        voice=gpu,
        voice_npu=npu,
    )


class CloneIn(BaseModel):
    name: str = Field(min_length=1, max_length=vc.NAME_MAX)
    transcript: str = Field(min_length=1, max_length=vc.TRANSCRIPT_MAX)
    #: The recording as base64 WAV (PCM16, at most 30 s).
    audio: str = Field(min_length=1, max_length=_AUDIO_B64_MAX)


class ClonePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=vc.NAME_MAX)
    transcript: str | None = Field(default=None, min_length=1, max_length=vc.TRANSCRIPT_MAX)


class DesignIn(BaseModel):
    #: What the voice should sound like, in the owner's words.
    description: str = Field(min_length=1, max_length=vc.DESCRIPTION_MAX)


class DescribeIn(BaseModel):
    #: The owner's few words to grow into a description; empty for a random voice.
    idea: str = Field(default="", max_length=voice_describe.IDEA_MAX)


class DescribeOut(BaseModel):
    description: str


class DesignOut(BaseModel):
    #: The sample as base64 WAV, ready to save as it stands with `transcript` as its words.
    audio: str
    seconds: float
    transcript: str


async def design_out(base: str, description: str) -> DesignOut:
    """VoiceDesign's sample for `description`; 422 for an empty one, 503 when it cannot run."""
    words = description.strip()
    if not words:
        raise HTTPException(status_code=422, detail="describe the voice")
    if not base:
        raise HTTPException(status_code=503, detail="tts service not configured")
    try:
        audio, seconds = await vc.design_sample(base, words)
    except vc.DesignFailed as exc:
        log.warning("voice_clone.design_failed", error=str(exc))
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return DesignOut(
        audio=base64.b64encode(audio).decode(), seconds=seconds, transcript=vc.DESIGN_SCRIPT
    )


class TranscribeIn(BaseModel):
    audio: str = Field(min_length=1, max_length=_AUDIO_B64_MAX)


def clip_from_b64(b64: str) -> tuple[bytes, float]:
    """The decoded, checked recording and its length; 422 with the reason when it is not one
    Gufo can clone from."""
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="the recording is not base64") from exc
    try:
        return data, vc.check_wav(data)
    except vc.BadRecording as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def clone_id_or_404(clone_id: str) -> str:
    if not re.fullmatch(vc.UUID, clone_id):
        raise HTTPException(status_code=404, detail="no such voice")
    return clone_id


@router.get("/brain/voice-clones")
async def list_clones(principal: PrincipalDep, clones: ClonesDep) -> list[CloneOut]:
    return [clone_out(c) for c in await clones.list(ctx_for(principal))]


@router.post("/brain/voice-clones", status_code=201)
async def add_clone(principal: PrincipalDep, clones: ClonesDep, body: CloneIn) -> CloneOut:
    audio, seconds = clip_from_b64(body.audio)
    name, transcript = body.name.strip(), body.transcript.strip()
    if not name or not transcript:
        raise HTTPException(status_code=422, detail="a voice needs a name and its words")
    return clone_out(await clones.add(ctx_for(principal), name, transcript, audio, seconds))


@router.post("/brain/voice-clones/design")
async def design_clone(
    principal: PrincipalDep, request: Request, settings: SettingsDep, body: DesignIn
) -> DesignOut:
    """A sample of a voice made from the owner's description, for them to hear and then save
    with POST /brain/voice-clones. Nothing is kept here: a design they don't like costs nothing."""
    # Base speaks the sample once it is kept, so a design without it makes a voice nothing says.
    if not (
        qwen_installed(settings, "qwen3-tts-1.7b-design")
        and qwen_installed(settings, "qwen3-tts-1.7b-base")
    ):
        raise HTTPException(status_code=503, detail="the voice designer is not installed")
    return await design_out(_brain_base(request), body.description)


@router.post("/brain/voice-clones/describe")
async def describe_voice(
    principal: PrincipalDep, request: Request, body: DescribeIn
) -> DescribeOut:
    """A description for the voice designer, written by the language model: grown from `idea`,
    or a random voice when it is empty. Nothing is kept; 503 when the model can't answer."""
    try:
        llm = cast(LlmRouter, request.app.state.llm_router)
        text = await voice_describe.describe(llm, body.idea)
    except Exception as e:  # noqa: BLE001 - the router's typed refusals and faults alike
        log.warning("voice_clone.describe_failed", error=type(e).__name__)
        text = ""
    if not text:
        raise HTTPException(status_code=503, detail="Couldn't think of a voice right now.")
    return DescribeOut(description=text)


@router.post("/brain/voice-clones/transcribe")
async def transcribe_clone(
    principal: PrincipalDep, settings: SettingsDep, body: TranscribeIn
) -> dict[str, str]:
    """What Parakeet hears in a recording, for the owner to correct before saving: Base copies
    a voice more closely when the transcript matches. Nothing is kept."""
    audio, _ = clip_from_b64(body.audio)
    if not settings.stt_url:
        raise HTTPException(status_code=503, detail="no speech-to-text on this box")
    try:
        result = await asyncio.wait_for(
            transcribe_audio_chunked(
                SttClient(settings.stt_url, timeout=_STT_TIMEOUT_S),
                None,
                STT_MODEL,
                audio,
                filename="voice-clone.wav",
            ),
            _STT_TIMEOUT_S,
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="transcription timed out") from exc
    except Exception as exc:  # noqa: BLE001 — the owner can type the words instead
        log.warning("voice_clone.transcribe_failed", error=type(exc).__name__)
        raise HTTPException(status_code=502, detail="transcription failed") from exc
    return {"text": ((result or {}).get("text") or "").strip()}


@router.patch("/brain/voice-clones/{clone_id}")
async def update_clone(
    principal: PrincipalDep, clones: ClonesDep, clone_id: str, body: ClonePatch
) -> CloneOut:
    name = body.name.strip() if body.name is not None else None
    transcript = body.transcript.strip() if body.transcript is not None else None
    if name == "" or transcript == "":
        raise HTTPException(status_code=422, detail="a voice needs a name and its words")
    done = await clones.update(
        ctx_for(principal), clone_id_or_404(clone_id), name=name, transcript=transcript
    )
    if done is None:
        raise HTTPException(status_code=404, detail="no such voice")
    return clone_out(done)


@router.get("/brain/voice-clones/{clone_id}/audio")
async def clone_audio(principal: PrincipalDep, clones: ClonesDep, clone_id: str) -> Response:
    """The recording itself, for the row's play button."""
    ref = await clones.reference(ctx_for(principal), clone_id_or_404(clone_id))
    if ref is None:
        raise HTTPException(status_code=404, detail="no such voice")
    return Response(content=ref[0], media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.delete("/brain/voice-clones/{clone_id}", status_code=204)
async def delete_clone(principal: PrincipalDep, clones: ClonesDep, clone_id: str) -> Response:
    if not await clones.delete(ctx_for(principal), clone_id_or_404(clone_id)):
        raise HTTPException(status_code=404, detail="no such voice")
    return Response(status_code=204)
