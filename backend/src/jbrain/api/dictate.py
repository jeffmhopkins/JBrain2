"""Hold-to-dictate: one spoken phrase in, its words out.

The composer listens on the phone and cuts the stream at each pause, so every call here is one
short phrase, never a recording. The phone owns the phrase boundaries and the spoken commands
(send, pause, resume, clear) because both turn on silence it measures as it happens; the box
only answers "what was said", so the same route serves a phrase and a command word alike.

Raw 16 kHz mono s16 in the body, the format `voiceMessage.ts` already produces, so the api
container needs no codec. Parakeet hears it on the box, so audio never leaves it.

With the live engine chosen (Models → Speech, `dictate_live`), a phrase the phone tags with its
listening (`?listen=&n=`) is also heard while it is said, and its words so far go out on that
listening's event stream; the final words still come back here.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Literal, cast

import structlog
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

from jbrain import dictate_live, phone_trail
from jbrain.api.deps import OwnerDep
from jbrain.api.endpoint import PANEL_RATE, _wav
from jbrain.api.notes import ctx_for
from jbrain.config import Settings
from jbrain.settings_store import SqlSettingsStore
from jbrain.transcribe import SttClient

log = structlog.get_logger()

router = APIRouter(prefix="/dictate", tags=["dictate"])

# The phone cuts a phrase at 30 s even if the speaker never pauses (`MAX_PHRASE_MS` in
# `dictation.ts`); a little slack on top so a late timer on a backgrounded tab is trimmed, not
# refused, which would drop the words.
MAX_PHRASE_MS = 30_000
MAX_PHRASE_BYTES = PANEL_RATE * 2 * (MAX_PHRASE_MS + 1_000) // 1000

# A phrase is a few seconds of speech, so a stalled engine must not hold the composer: past this
# the phrase is reported unheard and the phone moves on to the next one.
TIMEOUT_S = 20.0
# The phone gives up on a phrase at 25 s and sends it again; a phrase the live engine held first
# gets only what is left of this for its batch decode, so the two never pass it together.
PHRASE_BUDGET_S = 23.0


# The phone's own id for a listening (a UUID's hex), so the stream and its uploads find each other.
LISTEN_PATTERN = r"^[A-Za-z0-9_-]+$"

Engine = Literal["parakeet", "parakeet-unified"]


class Heard(BaseModel):
    text: str


class EngineInfo(BaseModel):
    id: Engine
    label: str
    live: bool
    available: bool
    loaded: bool
    disk_gb: float


class Engines(BaseModel):
    active: Engine
    engines: list[EngineInfo]


class EngineChoice(BaseModel):
    id: Engine


# The two engines as the Models card names them. Both are baked into tts-stt's image, so neither
# is downloaded or removed from the card: one is chosen.
_ENGINES: dict[str, tuple[str, bool, float, str]] = {
    dictate_live.BATCH: ("Parakeet TDT v2 · after each pause", False, 0.65, ""),
    dictate_live.LIVE: ("Parakeet Unified · live words", True, 0.65, "stt_live_"),
}


def _store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


async def active_engine(request: Request, owner: OwnerDep) -> str:
    raw = await _store(request).get(ctx_for(owner), dictate_live.ENGINE_KEY)
    return raw if raw in dictate_live.ENGINES else dictate_live.DEFAULT_ENGINE


async def _speech_health(settings: Settings) -> dict[str, object]:
    import httpx

    if not settings.brain_tts_url:
        return {}
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.brain_tts_url.rstrip('/')}/tts/health")
            resp.raise_for_status()
            body = resp.json()
            return body if isinstance(body, dict) else {}
    except Exception as exc:  # noqa: BLE001 — unknown reads as unavailable, never a 500
        log.info("dictate.health_failed", error=repr(exc))
        return {}


@router.get("/engines")
async def engines(owner: OwnerDep, request: Request) -> Engines:
    """Dictation's two engines, for the Models card's Speech rows: which one hears dictation,
    and whether each is baked into the box and loaded right now."""
    settings = cast(Settings, request.app.state.settings)
    health = await _speech_health(settings)
    out = []
    for key, (label, live, disk_gb, prefix) in _ENGINES.items():
        pre = prefix or "stt_"
        out.append(
            EngineInfo(
                id=cast(Engine, key),
                label=label,
                live=live,
                available=health.get(f"{pre}available") is True,
                loaded=health.get(f"{pre}loaded") is True,
                disk_gb=disk_gb,
            )
        )
    return Engines(active=cast(Engine, await active_engine(request, owner)), engines=out)


@router.put("/engine")
async def choose_engine(owner: OwnerDep, request: Request, body: EngineChoice) -> Engines:
    """One engine hears dictation at a time; voice notes, the room and every other recording
    stay on Parakeet TDT whichever is chosen."""
    await _store(request).upsert(ctx_for(owner), dictate_live.ENGINE_KEY, body.id)
    return await engines(owner, request)


@router.get("/live")
async def live_words(
    owner: OwnerDep,
    request: Request,
    listen: str = Query(..., min_length=8, max_length=64, pattern=LISTEN_PATTERN),
) -> StreamingResponse:
    """A listening's live words as server-sent events (`dictate_live.events`). The phone opens
    it as listening starts and tags each phrase's upload with the same `listen` id."""
    settings = cast(Settings, request.app.state.settings)
    live = bool(settings.brain_tts_url) and (
        await active_engine(request, owner) == dictate_live.LIVE
    )
    if live:
        dictate_live.warm_soon(settings.brain_tts_url)
    _hold(request)
    return StreamingResponse(
        dictate_live.events(listen, live),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("")
async def dictate(
    owner: OwnerDep,
    request: Request,
    listen: str | None = Query(default=None, min_length=8, max_length=64, pattern=LISTEN_PATTERN),
    n: int = Query(default=0, ge=0, le=1_000_000),
) -> Heard:
    settings = cast(Settings, request.app.state.settings)
    if not settings.stt_url:
        raise HTTPException(status_code=503, detail="speech recognition not configured")
    # Refused before it is read when the header says it is far past a phrase: the trim below
    # is for a late timer's few hundred ms, not for holding a runaway upload in memory.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > 2 * MAX_PHRASE_BYTES:
        raise HTTPException(status_code=413, detail="phrase too long")
    started = time.monotonic()
    live: dictate_live.LivePhrase | None = None
    channel: dictate_live.Channel | None = None
    if (
        listen
        and settings.brain_tts_url
        and await active_engine(request, owner) == dictate_live.LIVE
    ):
        channel = dictate_live.channels.get(listen)
        live = dictate_live.LivePhrase(settings.brain_tts_url, channel, n)
    try:
        pcm = await _read_phrase(request, live, lambda: _hold(request))
        if pcm is None:
            return Heard(text="")
        if live is not None:
            if pcm:
                words = await live.finish()
            else:
                await live.abandon()
                words = None
            live = None
            if words is not None:
                return Heard(text=words.strip())
            # The live engine failed somewhere along the phrase: the batch one hears it whole.
        if not pcm:
            raise HTTPException(status_code=400, detail="no audio")
    finally:
        if live is not None:
            await asyncio.shield(live.abandon())
        if channel is not None:
            # However the phrase ended, the phone stops showing its live words.
            dictate_live.done(channel, n)
    left = PHRASE_BUDGET_S - (time.monotonic() - started) if channel is not None else TIMEOUT_S
    client = SttClient(
        settings.stt_url, timeout=max(1.0, min(settings.stt_timeout, TIMEOUT_S, left))
    )
    asked = time.monotonic()
    audio_s = round(len(pcm) / dictate_live.BYTES_PER_S, 2)
    try:
        result = await client.transcribe(
            _wav(pcm),
            filename="dictate.wav",
            media_type="audio/wav",
        )
    except Exception as exc:  # noqa: BLE001 — any engine fault reads the same to the phone
        log.warning("dictate.stt_failed", error=repr(exc))
        phone_trail.box_note(
            "dictate.batch",
            ok=False,
            audio_s=audio_s,
            error=type(exc).__name__,
            took_s=round(time.monotonic() - asked, 2),
        )
        raise HTTPException(status_code=502, detail="speech recognition failed") from exc
    # The whole-phrase engine's time, beside the live one's (jbrain.phone_trail).
    phone_trail.box_note(
        "dictate.batch", ok=True, audio_s=audio_s, took_s=round(time.monotonic() - asked, 2)
    )
    return Heard(text=(result.text or "").strip())


def _hold(request: Request) -> None:
    """Background model work waits while audio arrives (jbrain.llm.dictation_hold)."""
    hold = getattr(request.app.state, "dictation_hold", None)
    if hold is not None:
        hold.mark()


async def _read_phrase(
    request: Request,
    live: dictate_live.LivePhrase | None,
    heard: Callable[[], None] = lambda: None,
) -> bytes | None:
    """The phrase's audio, read as it comes and handed to [live] as it arrives; None when the
    phone gave up on it mid-way. Read as it comes because JBrain Keyboard streams a phrase while
    it is being said (chunked, no length), so a runaway upload is cut here, not held whole."""
    body = bytearray()
    try:
        async for chunk in request.stream():
            heard()
            body += chunk
            if len(body) > 2 * MAX_PHRASE_BYTES:
                raise HTTPException(status_code=413, detail="phrase too long")
            if live is not None and len(body) <= MAX_PHRASE_BYTES:
                live.push(chunk)
    except ClientDisconnect:
        # The phone gave up on the phrase mid-way (too little of it was speech): nothing to hear.
        log.info("dictate.dropped", bytes=len(body))
        phone_trail.box_note("dictate.dropped", bytes=len(body))
        return None
    pcm = bytes(body)
    if len(pcm) > MAX_PHRASE_BYTES:
        log.info("dictate.trimmed", bytes=len(pcm), kept=MAX_PHRASE_BYTES)
        pcm = pcm[:MAX_PHRASE_BYTES]
    return pcm[: len(pcm) - len(pcm) % 2]
