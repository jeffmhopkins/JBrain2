"""Each voice's own sound: speed, pitch and effects saved with the voice (owner, 2026-12-31:
"Each voice needs the option to set pitch and speed, effects"), one map in app.settings.

The `brain_answer_*` keys stay the read-aloud's live sound, because the PWA's read-aloud, the
wall, the panel and a GrowBot persona that follows read-aloud all read them. They are kept equal
to the sound of the voice reading to you: switching voices loads the new voice's sound into
them, and changing that voice's sound writes through. A box that saved one global sound before
this map existed reads it as the sound of the voice it was set for, so nothing changes on update.
"""

import re
from dataclasses import dataclass
from typing import Any, Protocol

from jbrain.db.session import SessionContext
from jbrain.settings_store import (
    BRAIN_ANSWER_PITCH_MAX_ST,
    BRAIN_ANSWER_SPEED_MAX,
    BRAIN_ANSWER_SPEED_MIN,
)

VOICE_SOUNDS_KEY = "voice_sounds"
VOICE_SOUNDS_MAX = 200

#: The phone's own voice has no box id, so its sound is kept under this one.
NATIVE_KEY = "native"

# Read-aloud's own bounds, so a stored sound always fits Settings' model of one.
SPEED_MIN, SPEED_MAX = BRAIN_ANSWER_SPEED_MIN, BRAIN_ANSWER_SPEED_MAX
PITCH_MAX_ST = BRAIN_ANSWER_PITCH_MAX_ST

# Box voice ids are lower-case words with dashes and underscores ("kokoro-bm_lewis",
# "qwen3-clone-<uuid>"); anything else is refused at the edge rather than stored.
_VOICE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")


@dataclass(frozen=True)
class VoiceSound:
    speed: float = 1.0
    pitch: float = 0.0
    chorus: bool = False
    robot: bool = False

    def is_default(self) -> bool:
        return self == VoiceSound()

    def as_json(self) -> dict[str, Any]:
        return {
            "speed": self.speed,
            "pitch": self.pitch,
            "chorus": self.chorus,
            "robot": self.robot,
        }

    def params(self) -> dict[str, str]:
        """The query `/tts` takes for this sound, leaving out what is already the default."""
        out: dict[str, str] = {}
        if self.speed != 1.0:
            out["speed"] = str(self.speed)
        if self.pitch:
            out["pitch"] = str(self.pitch)
        if self.chorus:
            out["chorus"] = "1"
        if self.robot:
            out["robot"] = "1"
        return out


def valid_voice_key(key: str) -> bool:
    return bool(_VOICE_ID.match(key))


def sound_key(voice: str, engine: str = "piper") -> str:
    """Where a voice's sound is kept. A Qwen3 voice is one voice on either chip, so its NPU id
    shares the GPU id's sound: moving it to the other chip must not reset how it sounds."""
    if engine == "native":
        return NATIVE_KEY
    if voice.startswith("qwen3-npu-"):
        return "qwen3-" + voice[len("qwen3-npu-") :]
    return voice


def _number(raw: object, default: float, low: float, high: float) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return default
    return max(low, min(high, float(raw)))


def _sound(raw: object) -> VoiceSound | None:
    if not isinstance(raw, dict):
        return None
    return VoiceSound(
        speed=_number(raw.get("speed"), 1.0, SPEED_MIN, SPEED_MAX),
        pitch=_number(raw.get("pitch"), 0.0, -PITCH_MAX_ST, PITCH_MAX_ST),
        chorus=raw.get("chorus") is True,
        robot=raw.get("robot") is True,
    )


def sanitize(raw: object) -> dict[str, VoiceSound]:
    """The stored map, with anything malformed dropped: it shapes every clip read aloud."""
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, VoiceSound] = {}
    for key, value in raw.items():
        if len(clean) >= VOICE_SOUNDS_MAX:
            break
        if not isinstance(key, str) or not valid_voice_key(key):
            continue
        sound = _sound(value)
        if sound is not None and not sound.is_default():
            clean[key] = sound
    return clean


class _Store(Protocol):
    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any: ...
    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None: ...
    async def brain_answer_voice(self, ctx: SessionContext) -> str: ...
    async def brain_read_aloud_engine(self, ctx: SessionContext) -> Any: ...
    async def brain_answer_speed(self, ctx: SessionContext) -> float: ...
    async def brain_answer_pitch(self, ctx: SessionContext) -> float: ...
    async def brain_answer_chorus(self, ctx: SessionContext) -> bool: ...
    async def brain_answer_robot(self, ctx: SessionContext) -> bool: ...


async def live_sound(store: _Store, ctx: SessionContext) -> VoiceSound:
    """The read-aloud's sound as the `brain_answer_*` keys hold it now."""
    return VoiceSound(
        speed=await store.brain_answer_speed(ctx),
        pitch=await store.brain_answer_pitch(ctx),
        chorus=await store.brain_answer_chorus(ctx),
        robot=await store.brain_answer_robot(ctx),
    )


async def current_key(store: _Store, ctx: SessionContext) -> str:
    return sound_key(await store.brain_answer_voice(ctx), await store.brain_read_aloud_engine(ctx))


async def stored_sounds(store: _Store, ctx: SessionContext) -> dict[str, VoiceSound]:
    """The map as saved, without the reading voice's live sound laid over it."""
    return sanitize(await store.get(ctx, VOICE_SOUNDS_KEY, {}))


async def voice_sounds(store: _Store, ctx: SessionContext) -> dict[str, VoiceSound]:
    """Every voice's sound. The voice reading to you always carries the live sound, so a box
    whose one global sound predates this map shows it on the voice it was set for."""
    sounds = await stored_sounds(store, ctx)
    key = await current_key(store, ctx)
    live = await live_sound(store, ctx)
    if live.is_default():
        sounds.pop(key, None)
    else:
        sounds[key] = live
    return sounds


async def sound_of(store: _Store, ctx: SessionContext, voice: str) -> VoiceSound:
    """The sound `voice` speaks with, wherever it speaks (a video's narrator, for one)."""
    return (await voice_sounds(store, ctx)).get(sound_key(voice), VoiceSound())


async def save(store: _Store, ctx: SessionContext, sounds: dict[str, VoiceSound]) -> None:
    await store.upsert(
        ctx,
        VOICE_SOUNDS_KEY,
        {k: s.as_json() for k, s in list(sounds.items())[:VOICE_SOUNDS_MAX] if not s.is_default()},
    )
