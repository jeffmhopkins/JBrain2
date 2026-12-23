"""The box's sound tagger: CED-tiny in `tts-stt` (`POST /tag`), and the sounds a door cares about.

CED scores a clip against AudioSet's 527 classes and answers the likeliest, best first. That is
what tells "someone is talking" or "someone knocked" from a truck or the wind, cheaply, before
anything is sent to Parakeet (docs/plans/DOOR_TALK_PLAN.md §5).
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

TAG_TIMEOUT_S = 20.0

# The AudioSet labels the door listens for, and the score each must reach to count. Guesses
# until A5 hears a real porch: speech is easy for CED, a knock less so.
DOOR_SOUNDS: dict[str, float] = {
    "Speech": 0.30,
    "Knock": 0.20,
    "Doorbell": 0.20,
    "Ding-dong": 0.20,
    "Dog": 0.30,
    "Vehicle": 0.40,
}
SPEECH = "Speech"


@dataclass(frozen=True)
class Tag:
    label: str
    score: float


class TaggerUnavailable(Exception):
    """No tagger on this box, or it failed; the caller carries on without tags."""


class SoundTagger:
    def __init__(self, tts_url: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self._base = tts_url.rstrip("/")
        self._transport = transport

    async def tag(self, wav: bytes) -> list[Tag]:
        if not self._base:
            raise TaggerUnavailable("no sound tagger on this box")
        try:
            async with httpx.AsyncClient(timeout=TAG_TIMEOUT_S, transport=self._transport) as h:
                resp = await h.post(
                    f"{self._base}/tag", content=wav, headers={"Content-Type": "audio/wav"}
                )
            resp.raise_for_status()
            raw = resp.json().get("tags")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise TaggerUnavailable(f"the sound tagger failed: {type(exc).__name__}") from None
        return parse_tags(raw)


def parse_tags(raw: object) -> list[Tag]:
    out: list[Tag] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            label, score = item
            if isinstance(label, str) and isinstance(score, (int, float)):
                out.append(Tag(label, float(score)))
    return out


def door_sounds(tags: list[Tag]) -> list[Tag]:
    """The tags that clear their door floor, best first."""
    return [t for t in tags if t.score >= DOOR_SOUNDS.get(t.label, 2.0)]


def heard_speech(tags: list[Tag]) -> bool:
    return any(t.label == SPEECH and t.score >= DOOR_SOUNDS[SPEECH] for t in tags)
