"""Qwen3 speech on Box vitals: each render `gufo-tts` does on the GPU, listed like a model call.

Kokoro speaks on the CPU and is left out: Box vitals explains the GPU. A Qwen3 voice (a named
`qwen3-<speaker>`, a clone, or VoiceDesign making one) holds the GPU for as long as the clip
takes, and read-aloud, the panels, door talk and narration all reach it through tts-stt, so
every api path that asks for one opens this scope around the request.

The words themselves are never kept, nor the preview of the turn around the clip: read-aloud
has no scope to say whether they came from a chat that reads health or location, and host
telemetry holds no domain data. The row says how many characters and in which voice.

Two Qwen3 paths never reach the api and are not listed yet: a GrowBot creature's named voice
and the wall kiosk's read-aloud each ask tts-stt's `/tts` directly.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from jbrain import model_calls

# The voice ids gufo-tts renders (`audio.voice_clones`): every Qwen3 voice, named or cloned,
# including the NPU's retired ids, which tts-stt now speaks on the GPU.
_GPU_PREFIX = "qwen3-"

SPEAKING = "Qwen3 speech"
DESIGNING = "Qwen3 voice design"


def on_gpu(voice: str) -> bool:
    return voice.startswith(_GPU_PREFIX)


def _voice_name(voice: str) -> str:
    if "clone-" in voice:
        return "a cloned voice"
    return voice.removeprefix("qwen3-npu-").removeprefix(_GPU_PREFIX)


@asynccontextmanager
async def speaking(voice: str, words: str) -> AsyncIterator[model_calls.Call | None]:
    """Record one Qwen3 clip for the block; nothing for a voice that is not on the GPU."""
    if not on_gpu(voice):
        yield None
        return
    async with model_calls.track(
        model_calls.SPEECH,
        SPEAKING,
        model="qwen3-tts",
        kind=SPEAKING,
        detail=f"{len(words)} characters · {_voice_name(voice)}",
        bare_errors=True,
        keep_preview=False,
    ) as call:
        yield call


@asynccontextmanager
async def designing(description: str) -> AsyncIterator[model_calls.Call]:
    """Record one VoiceDesign sample for the block."""
    async with model_calls.track(
        model_calls.SPEECH,
        DESIGNING,
        model="qwen3-tts-voicedesign",
        kind=DESIGNING,
        detail=f"a voice from a {len(description)}-character description",
        bare_errors=True,
        keep_preview=False,
    ) as call:
        yield call
