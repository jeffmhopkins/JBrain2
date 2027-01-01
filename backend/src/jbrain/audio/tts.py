"""The box's speech (`tts-stt`) to a WAV, for every server-side place that speaks: the desk
panel and the watch, panel notices and TV announcements, a camera's speaker and door talk.

`speak` is the one render: the owner's read-aloud voice (`panel_agent.owner_voice`) and its
effects, so jerv sounds the same everywhere as in the PWA. A Kokoro or named Qwen3 voice is
tts-stt's `GET /tts`; a cloned or designed voice (`qwen3-clone-<uuid>`) is `POST /tts/clone`
with its recording, because `/tts` does not know a clone and speaks Kokoro's default voice for
it (owner, 2026-12-31: "anywhere that can handle voice can now handle the new engine").
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import structlog

from jbrain.audio import speech_calls
from jbrain.audio import voice_clones as vc

if TYPE_CHECKING:
    from jbrain.api.panel_agent import Voice

log = structlog.get_logger(__name__)

TTS_TIMEOUT_S = 60.0


class SpeechUnavailable(Exception):
    """No speech service, or it failed."""


async def speak_wav(
    tts_url: str,
    params: dict[str, str],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = TTS_TIMEOUT_S,
    listed: bool = True,
) -> bytes:
    """tts-stt's `GET /tts` for `params` (`panel_agent.tts_params`). Prefer `speak`, which also
    knows the owner's cloned voices. `listed` False keeps a clip off Box vitals that is not
    what its voice id says (a clone with no recording, which tts-stt speaks with Kokoro)."""
    base = tts_url.rstrip("/")
    if not base:
        raise SpeechUnavailable("this box has no speech service configured")
    try:
        async with (
            speech_calls.speaking(
                params.get("voice", "") if listed else "", params.get("text", "")
            ) as call,
            httpx.AsyncClient(timeout=timeout_s, transport=transport) as http,
        ):
            resp = await http.get(f"{base}/tts", params=params)
            # Said here, not by raise_for_status inside the block: its message quotes the
            # URL, and the URL carries the words the row must never keep.
            if call is not None and resp.status_code != 200:
                call.failed(f"tts-stt answered {resp.status_code}")
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise SpeechUnavailable(f"the speech service failed: {type(exc).__name__}") from None
    return resp.content


async def speak(
    tts_url: str,
    voice: Voice | None,
    words: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = TTS_TIMEOUT_S,
) -> bytes:
    """`words` as one whole WAV in `voice` (None: tts-stt's default voice)."""
    from jbrain.api import panel_agent  # noqa: PLC0415 - the api imports this module

    params = panel_agent.tts_params(voice, words)
    clone = vc.parse_clone_id(params.get("voice", ""))
    if clone is None or voice is None or voice.reference is None:
        if clone is not None:
            # A clone deleted on another device: tts-stt speaks its default voice for the id.
            log.warning("tts.clone_without_recording")
        return await speak_wav(
            tts_url, params, transport=transport, timeout_s=timeout_s, listed=clone is None
        )
    base = tts_url.rstrip("/")
    if not base:
        raise SpeechUnavailable("this box has no speech service configured")
    try:
        resp = await vc.render_clone(
            base,
            params["text"],
            voice.reference,
            npu=clone[1],
            params=params,
            transport=transport,
            budget_s=timeout_s,
        )
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise SpeechUnavailable(f"the speech service failed: {type(exc).__name__}") from None
    return resp.content
