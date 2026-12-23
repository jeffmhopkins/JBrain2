"""What a stretch of sound held: how loud, which sounds, and the words if it was speech.

Shared by jerv's `camera_listen` and the owner's and debug listen routes, so all three judge a
clip the same way: the CED tagger first, and Parakeet only when it heard speech (or, with no
tagger to ask, when the clip was loud enough to be worth a try). Nothing here keeps the audio.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import structlog

from jbrain.audio.pcm import duration_s, peak_dbfs, rms_dbfs, wav_bytes
from jbrain.audio.tagger import SoundTagger, Tag, TaggerUnavailable, heard_speech
from jbrain.transcribe import TranscribeClient

log = structlog.get_logger()

# With no tagger to ask, a clip this loud is worth sending to Parakeet anyway.
TRANSCRIBE_WITHOUT_TAGS_DBFS = -45.0


@dataclass(frozen=True)
class Heard:
    seconds: float
    level_dbfs: float
    peak_dbfs: float
    tagged: bool
    tags: list[Tag] = field(default_factory=list)
    speech: bool = False
    # None: not transcribed (no speech, or no speech-to-text); "" heard speech, made out nothing.
    transcript: str | None = None
    stt_failed: bool = False


async def hear(pcm: bytes, *, tagger: SoundTagger | None, stt: TranscribeClient | None) -> Heard:
    level, peak = rms_dbfs(pcm), peak_dbfs(pcm)
    wav = wav_bytes(pcm)
    tags: list[Tag] = []
    tagged = False
    if tagger is not None:
        try:
            tags = await tagger.tag(wav)
            tagged = True
        except TaggerUnavailable as exc:
            log.info("hearing.untagged", error=str(exc))
    speech = heard_speech(tags) if tagged else level >= TRANSCRIBE_WITHOUT_TAGS_DBFS
    transcript: str | None = None
    stt_failed = False
    if speech and stt is not None:
        try:
            transcript = (
                await stt.transcribe(wav, filename="camera.wav", media_type="audio/wav")
            ).text.strip()
        except Exception as exc:  # noqa: BLE001 — a failed transcript still reports the sounds
            log.warning("hearing.stt_failed", error=repr(exc))
            stt_failed = True
    return Heard(
        seconds=duration_s(pcm),
        level_dbfs=level,
        peak_dbfs=peak,
        tagged=tagged,
        tags=tags,
        speech=speech,
        transcript=transcript,
        stt_failed=stt_failed,
    )
