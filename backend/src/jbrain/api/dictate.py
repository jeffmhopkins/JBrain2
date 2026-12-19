"""Hold-to-dictate: one spoken phrase in, its words out.

The composer listens on the phone and cuts the stream at each pause, so every call here is one
short phrase, never a recording. The phone owns the phrase boundaries and the spoken commands
(send, pause, resume, clear) because both turn on silence it measures as it happens; the box
only answers "what was said", so the same route serves a phrase and a command word alike.

Raw 16 kHz mono s16 in the body, the format `voiceMessage.ts` already produces, so the api
container needs no codec. Parakeet hears it when that engine is picked in Settings, whisper
otherwise (`WhisperCppClient`'s route), so audio never leaves the box.
"""

from __future__ import annotations

from typing import cast

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from jbrain.api.deps import OwnerDep
from jbrain.api.endpoint import PANEL_RATE, _wav
from jbrain.config import Settings
from jbrain.transcribe import WhisperCppClient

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


class Heard(BaseModel):
    text: str


@router.post("")
async def dictate(owner: OwnerDep, request: Request) -> Heard:
    settings = cast(Settings, request.app.state.settings)
    if not settings.whisper_url:
        raise HTTPException(status_code=503, detail="speech recognition not configured")
    # Refused before it is read when the header says it is far past a phrase: the trim below
    # is for a late timer's few hundred ms, not for holding a runaway upload in memory.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > 2 * MAX_PHRASE_BYTES:
        raise HTTPException(status_code=413, detail="phrase too long")
    pcm = await request.body()
    if len(pcm) > MAX_PHRASE_BYTES:
        log.info("dictate.trimmed", bytes=len(pcm), kept=MAX_PHRASE_BYTES)
        pcm = pcm[:MAX_PHRASE_BYTES]
    pcm = pcm[: len(pcm) - len(pcm) % 2]
    if not pcm:
        raise HTTPException(status_code=400, detail="no audio")
    client = WhisperCppClient(
        base_url=settings.whisper_url,
        model=settings.whisper_model,
        timeout=min(settings.whisper_timeout, TIMEOUT_S),
    )
    seconds = len(pcm) / (PANEL_RATE * 2)
    try:
        result = await client.transcribe(
            _wav(pcm),
            filename="dictate.wav",
            media_type="audio/wav",
            # Whisper's window sized to the phrase (see `transcribe`); Parakeet ignores it.
            audio_ctx=max(160, min(1500, int(seconds * 50 * 1.5))),
            language="en",
        )
    except Exception as exc:  # noqa: BLE001 — any engine fault reads the same to the phone
        log.warning("dictate.stt_failed", error=repr(exc))
        raise HTTPException(status_code=502, detail="speech recognition failed") from exc
    return Heard(text=(result.text or "").strip())
