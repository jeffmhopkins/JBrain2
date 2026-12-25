"""Hold-to-dictate: one spoken phrase in, its words out.

The composer listens on the phone and cuts the stream at each pause, so every call here is one
short phrase, never a recording. The phone owns the phrase boundaries and the spoken commands
(send, pause, resume, clear) because both turn on silence it measures as it happens; the box
only answers "what was said", so the same route serves a phrase and a command word alike.

Raw 16 kHz mono s16 in the body, the format `voiceMessage.ts` already produces, so the api
container needs no codec. Parakeet hears it on the box, so audio never leaves it.
"""

from __future__ import annotations

from typing import cast

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

from jbrain.api.deps import OwnerDep
from jbrain.api.endpoint import PANEL_RATE, _wav
from jbrain.config import Settings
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


class Heard(BaseModel):
    text: str


@router.post("")
async def dictate(owner: OwnerDep, request: Request) -> Heard:
    settings = cast(Settings, request.app.state.settings)
    if not settings.stt_url:
        raise HTTPException(status_code=503, detail="speech recognition not configured")
    # Refused before it is read when the header says it is far past a phrase: the trim below
    # is for a late timer's few hundred ms, not for holding a runaway upload in memory.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > 2 * MAX_PHRASE_BYTES:
        raise HTTPException(status_code=413, detail="phrase too long")
    # Read as it comes: JBrain Keyboard streams a phrase while it is being said (chunked, no
    # length), so a runaway upload is cut here rather than held whole.
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > 2 * MAX_PHRASE_BYTES:
                raise HTTPException(status_code=413, detail="phrase too long")
    except ClientDisconnect:
        # The phone gave up on the phrase mid-way (too little of it was speech): nothing to hear.
        log.info("dictate.dropped", bytes=len(body))
        return Heard(text="")
    pcm = bytes(body)
    if len(pcm) > MAX_PHRASE_BYTES:
        log.info("dictate.trimmed", bytes=len(pcm), kept=MAX_PHRASE_BYTES)
        pcm = pcm[:MAX_PHRASE_BYTES]
    pcm = pcm[: len(pcm) - len(pcm) % 2]
    if not pcm:
        raise HTTPException(status_code=400, detail="no audio")
    client = SttClient(settings.stt_url, timeout=min(settings.stt_timeout, TIMEOUT_S))
    try:
        result = await client.transcribe(
            _wav(pcm),
            filename="dictate.wav",
            media_type="audio/wav",
        )
    except Exception as exc:  # noqa: BLE001 — any engine fault reads the same to the phone
        log.warning("dictate.stt_failed", error=repr(exc))
        raise HTTPException(status_code=502, detail="speech recognition failed") from exc
    return Heard(text=(result.text or "").strip())
