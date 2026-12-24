"""The box's voiceprints: CAM++ in `tts-stt` (`POST /voiceprint`), 512 numbers for a voice.

What the GrowBot's Voices tab teaches it from (docs/plans/VOICE_ID_PLAN.md): the PWA's clip goes
to the speech service and only the print comes back to be kept. The clip itself is never stored.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

VOICEPRINT_TIMEOUT_S = 20.0


@dataclass(frozen=True)
class Print:
    vector: list[float]
    seconds: float


class VoiceprintUnavailable(Exception):
    """No voiceprint model on this box, or it failed."""


class TooShort(Exception):
    """The clip held too little voice to know it by."""


class VoiceprintClient:
    def __init__(self, tts_url: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self._base = tts_url.rstrip("/")
        self._transport = transport

    async def voiceprint(self, wav: bytes) -> Print:
        if not self._base:
            raise VoiceprintUnavailable("no speech service on this box")
        try:
            async with httpx.AsyncClient(
                timeout=VOICEPRINT_TIMEOUT_S, transport=self._transport
            ) as h:
                resp = await h.post(
                    f"{self._base}/voiceprint", content=wav, headers={"Content-Type": "audio/wav"}
                )
        except httpx.HTTPError as exc:
            why = f"the speech service failed: {type(exc).__name__}"
            raise VoiceprintUnavailable(why) from None
        if resp.status_code == 422:
            raise TooShort("too little voice in that clip")
        if resp.status_code != 200:
            raise VoiceprintUnavailable(f"the speech service answered {resp.status_code}")
        try:
            body = resp.json()
            vector = [float(x) for x in body["voiceprint"]]
            seconds = float(body["seconds"])
        except (ValueError, KeyError, TypeError):
            raise VoiceprintUnavailable("the speech service answered no voiceprint") from None
        return Print(vector=vector, seconds=seconds)
