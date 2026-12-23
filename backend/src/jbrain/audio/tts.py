"""Kokoro on the box (`tts-stt`'s `GET /tts`) to a WAV, for a camera's speaker.

`params` is `panel_agent.tts_params(voice, text)`: the read-aloud voice and its effects, so
jerv sounds the same at the door as in the PWA.
"""

from __future__ import annotations

import httpx

TTS_TIMEOUT_S = 60.0


class SpeechUnavailable(Exception):
    """No speech service, or it failed."""


async def speak_wav(
    tts_url: str, params: dict[str, str], *, transport: httpx.AsyncBaseTransport | None = None
) -> bytes:
    base = tts_url.rstrip("/")
    if not base:
        raise SpeechUnavailable("this box has no speech service configured")
    try:
        async with httpx.AsyncClient(timeout=TTS_TIMEOUT_S, transport=transport) as http:
            resp = await http.get(f"{base}/tts", params=params)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise SpeechUnavailable(f"the speech service failed: {type(exc).__name__}") from None
    return resp.content
