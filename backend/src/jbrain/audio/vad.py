"""Turn-taking by loudness: when a visitor starts and stops talking (DOOR_TALK_PLAN.md §3).

Not a speech detector: a truck is loud too. It only says when sound rose over the street's own
noise and when it fell back, so the door loop knows when to stop listening; whether it was speech
is the CED tagger's and Parakeet's call. The floor follows the quiet frames, so a windy or rainy
evening raises the bar instead of reading as someone talking.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from jbrain.audio.pcm import RATE, SAMPLE_BYTES, rms_dbfs

FRAME_MS = 20
FRAME_BYTES = RATE * FRAME_MS // 1000 * SAMPLE_BYTES
# A voice at a door is well over the street's floor; 10 dB keeps a passing breeze under it.
MARGIN_DB = 10.0
# Quieter than this is never a voice, however still the night.
MIN_VOICE_DBFS = -50.0
# Where the floor starts before it has heard any quiet.
START_FLOOR_DBFS = -60.0
# How fast the floor follows quiet frames (per frame); slow, so a pause in speech does not
# drag it up.
FLOOR_FOLLOW = 0.05
# And faster down, so a car that has passed stops holding the bar up.
FLOOR_FALL = 0.2


@dataclass(frozen=True)
class Endpoint:
    kind: Literal["start", "end"]
    at_ms: int


class Endpointer:
    """Feed it PCM as it arrives; it answers `start` once sound has held `start_ms`, then `end`
    after `end_ms` of quiet or once `max_ms` of talking has passed."""

    def __init__(self, *, start_ms: int = 120, end_ms: int = 800, max_ms: int = 20_000) -> None:
        self.start_ms, self.end_ms, self.max_ms = start_ms, end_ms, max_ms
        self.floor = START_FLOOR_DBFS
        self.talking = False
        self.done = False
        self._buf = b""
        self._at_ms = 0
        self._loud_ms = 0
        self._quiet_ms = 0
        self._started_ms = 0

    @property
    def at_ms(self) -> int:
        """How much audio it has been fed."""
        return self._at_ms

    def _voiced(self, level: float) -> bool:
        return level >= max(MIN_VOICE_DBFS, self.floor + MARGIN_DB)

    def feed(self, pcm: bytes) -> list[Endpoint]:
        out: list[Endpoint] = []
        self._buf += pcm
        while len(self._buf) >= FRAME_BYTES and not self.done:
            frame, self._buf = self._buf[:FRAME_BYTES], self._buf[FRAME_BYTES:]
            self._at_ms += FRAME_MS
            level = rms_dbfs(frame)
            voiced = self._voiced(level)
            if level < self.floor:
                self.floor += (level - self.floor) * FLOOR_FALL
            elif not voiced:
                self.floor += (level - self.floor) * FLOOR_FOLLOW
            if not self.talking:
                self._loud_ms = self._loud_ms + FRAME_MS if voiced else 0
                if self._loud_ms >= self.start_ms:
                    self.talking = True
                    self._started_ms = self._at_ms - self._loud_ms
                    self._quiet_ms = 0
                    out.append(Endpoint("start", self._started_ms))
                continue
            self._quiet_ms = 0 if voiced else self._quiet_ms + FRAME_MS
            if self._quiet_ms >= self.end_ms or self._at_ms - self._started_ms >= self.max_ms:
                self.done = True
                out.append(Endpoint("end", self._at_ms))
        return out
