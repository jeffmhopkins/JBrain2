#!/usr/bin/env python3
"""Warm-model Kokoro TTS server for the JBrain2 `tts-stt` speech service.

The box's read-aloud voice: renders answer text to WAV with Kokoro-82M and returns the
audio. The ~310 MB Kokoro model loads once (lazily, on the first render) and is held
resident so each clip renders fast instead of cold-loading the model every time. The same
server on :8801 also answers the box's speech-to-text (Parakeet, `stt_parakeet.py`), its
sound tagger (CED-tiny) and its voiceprints (CAM++, `voiceprint.py`).

Reached over the internal docker network only (no LAN port): the authenticated api
proxies it for the PWA read-aloud + Settings sample (`/api/brain/tts`,
`/api/brain/voices`), and the `wall` display forwards its own read-aloud here. It
touches NO database and NO user data — only the answer TEXT the owner asked to be
read, rendered to audio and returned; nothing is stored.

Kokoro is ONE onnx model + a voice-styles bin that together serve many voices, each a
selectable id "kokoro-<voice>". Phonemization goes through misaki (better English than
espeak, and the ONLY path on which the KOKORO_LEXICON pronunciation overrides apply); when
misaki is unavailable Kokoro falls back to its own built-in espeak — GET /tts/health reports
which. When Kokoro itself isn't provisioned the box lists no voices and read-aloud falls back
to the caller's own device voice (there is no other on-box engine — piper was removed).

Stdlib only — no web framework, no piper.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import heapq
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from array import array
from email.policy import default as email_policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from collections.abc import Iterator
from typing import Any

# The Parakeet STT half lives beside this file. Run as a script its folder is already on the
# path; loaded by file path (the api's tests) it is not.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import stt_live  # noqa: E402
import stt_parakeet  # noqa: E402

try:
    import voiceprint  # noqa: E402
except ImportError:  # no numpy (the system-python fallback): the box knows no voices
    voiceprint = None

# A short lead of silence so a cold audio-sink resume clips the silence, not the first
# word (the page's WebAudio keep-alive is the real fix; this is a backstop). Requested
# only on the FIRST clip of a turn — continuation clips send ?lead=0 for gapless playback.
LEAD_MS = int(os.environ.get("BRAIN_TTS_LEAD_MS", "400"))
# Longest single render the page requests — it splits a reply into sentence-sized clips,
# so this bounds one chunk, not the whole answer.
TTS_CHUNK_CAP = 1000

# --- Kokoro-82M: the on-box TTS engine (Apache-2.0) -----------------------------------------
# Kokoro is ONE onnx model + a voice-styles bin that together serve many voices, all under the
# one KOKORO_DIR. We surface a curated set as ids "kokoro-<voice>", selectable ONLY when the
# weights are baked on disk — a box without them lists no voices (read-aloud then uses the
# device voice) rather than dead entries. Keep KOKORO_MODEL/KOKORO_VOICES_FILE in step with the
# bake block in Dockerfile.tts-stt (the test guards this).
KOKORO_DIR = Path(os.environ.get("BRAIN_KOKORO_DIR", "/opt/kokoro"))
KOKORO_MODEL = "kokoro-v1.0.onnx"
KOKORO_VOICES_FILE = "voices-v1.0.bin"
KOKORO_ID_PREFIX = "kokoro-"
# Audiobook pacing (env-tunable; both default to NO-OP so chat answers are unchanged — the owner
# dials them in by ear after a listen). SPEED < 1.0 reads slower/warmer; TRAIL_MS appends silence
# after each Kokoro clip for a beat between sentences. Per-request `speed`/`trail` on /tts override
# these (for the future story-vs-answer modes). Kokoro only; clamped at use. Parsed defensively so a
# typo'd env can't crash the always-on TTS service.
try:
    KOKORO_SPEED = float(os.environ.get("BRAIN_KOKORO_SPEED", "1.0"))
except ValueError:
    KOKORO_SPEED = 1.0
try:
    KOKORO_TRAIL_MS = int(os.environ.get("BRAIN_KOKORO_TRAIL_MS", "0"))
except ValueError:
    KOKORO_TRAIL_MS = 0
# Pitch shift in SEMITONES (Kokoro renders a fixed pitch; this shifts the finished audio). 0 =
# no-op (unchanged). Per-request `pitch` on /tts overrides it. Applied AFTER render via ffmpeg,
# so it composes with `speed` (which Kokoro applies natively). Clamped at use; parsed defensively.
try:
    KOKORO_PITCH = float(os.environ.get("BRAIN_KOKORO_PITCH", "0.0"))
except ValueError:
    KOKORO_PITCH = 0.0
# A single ffmpeg atempo stage spans 0.5–2.0, exactly the tempo compensation for ±12 semitones,
# so that is the pitch clamp — beyond it the voice is unusable anyway.
KOKORO_PITCH_MAX_ST = 12.0
# Chorus: a fixed two-voice ffmpeg `chorus` preset that thickens/doubles the voice. On/off only
# (per-request `chorus=1`), env default below. Applied in the SAME ffmpeg pass as pitch.
KOKORO_CHORUS = os.environ.get("BRAIN_KOKORO_CHORUS", "").strip().lower() in ("1", "true", "yes", "on")
# in_gain:out_gain : then one delay/decay/speed/depth per chorused voice (two here).
_CHORUS_FILTER = "chorus=0.6:0.9:50|60:0.4|0.32:0.25|0.4:2|2.3"
# Robot: a whole voice character (on/off, per-request `robot=1`) — a slight pitch-up, a short
# metallic echo, a band-pass (telephone-ish 200–3500 Hz), a formant EQ bump, and a gain lift.
# The pitch stage is rebuilt per-sample-rate in _apply_fx; this is the fixed tail after it.
KOKORO_ROBOT = os.environ.get("BRAIN_KOKORO_ROBOT", "").strip().lower() in ("1", "true", "yes", "on")
_ROBOT_PITCH_RATIO = 1.08
_ROBOT_TAIL = "aecho=0.8:0.7:7|14:0.5|0.3,highpass=f=200,lowpass=f=3500,equalizer=f=1500:t=q:w=1.5:g=4,volume=1.8"
# The exposed Kokoro voices: the ENGLISH v1.0 roster only (American af_/am_, British bf_/bm_) —
# read-aloud renders with lang="en-us", so the model's French/Japanese/etc. voices would
# mispronounce English and are deliberately omitted. Names are the model's own voice ids and are
# stable for the pinned v1.0 weights; af_heart (Kokoro's default/highest-quality voice) leads so
# it's the pick when the owner first switches to Kokoro. The Settings picker groups these under a
# single "Kokoro" entry that reveals a second dropdown of the full list.
CURATED_KOKORO_VOICES: tuple[str, ...] = (
    # American English — female
    "af_heart", "af_bella", "af_nicole", "af_aoede", "af_kore", "af_sarah",
    "af_sky", "af_nova", "af_alloy", "af_jessica", "af_river",
    # American English — male
    "am_michael", "am_puck", "am_fenrir", "am_echo", "am_eric", "am_liam",
    "am_onyx", "am_adam", "am_santa",
    # British English — female then male
    "bf_emma", "bf_isabella", "bf_alice", "bf_lily",
    "bm_george", "bm_fable", "bm_daniel", "bm_lewis",
)

# Pronunciation overrides for words misaki/espeak get wrong — keyed by lowercased word, valued by
# misaki PHONEMES (misaki's alphabet, not raw IPA; e.g. Kokoro → "kˈOkəɹO"). Emitted as misaki
# inline overrides "[word](/phonemes/)" and applied ONLY on the misaki path (espeak can't read the
# markup). Empty by default — nothing is guessed; the owner adds an entry by running misaki on the
# box to get the word's phonemes, then dropping it here (see deploy/tts-stt/README.md). Case-
# insensitive whole-word match.
KOKORO_LEXICON: dict[str, str] = {
    # Titusville, FL — misaki/espeak stress the first vowel wrong; this says "TIGHT-us-vill"
    # (capital I = /aɪ/, same convention as the kˈOkəɹO example above). Verify by ear on the box
    # and re-derive with the README command if it drifts.
    "titusville": "tˈItəsvɪl",
}

# Curated NARRATOR blends: a blend id "kokoro-<key>" whose voice is a weighted average of real
# Kokoro voice style matrices — a custom timbre no single baked voice gives. Each key maps to
# ((voice, weight), …); weights should sum to ~1 (the style row is used directly, no
# renormalization). Owner-tunable by ear — retune the voices/weights or add blends. The referenced
# voices must be real English voices in the bin (a test guards they're in CURATED_KOKORO_VOICES).
KOKORO_BLENDS: dict[str, tuple[tuple[str, float], ...]] = {
    "narrator": (("am_michael", 0.6), ("af_nicole", 0.4)),
}

# Verbose per-clip tracing, pushed on by the app ({"kind": "tts_debug", "on": bool} to
# /event) while a debug-console token is live — logs each render's voice-as-received,
# resolved speaker, bytes and elapsed ms. Failures ALWAYS log; this adds the success trace.
_tts_debug = [False]

# Most Kokoro sessions held at once. A video's narration sends several lines together, and one
# session behind one lock made them queue; separate sessions each bring their own thread pool. A
# session scales worse the more threads it gets (measured on a 4-core container: 4 threads ran 3x one
# thread, and 4 one-thread sessions beat one 4-thread session by 25%). Each extra session is
# about 470 MB resident (measured), loaded only when every session is busy and then kept, so
# read-aloud alone still holds one until the first burst.
def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


KOKORO_SESSIONS = max(1, _env_int("BRAIN_KOKORO_SESSIONS", 3))
# Threads for each session after the first. The first keeps onnxruntime's default (every
# physical core, spinning between ops), so a lone read-aloud clip is exactly as fast as before.
# The extras share out half the logical CPUs (one per core on an SMT box) and don't spin: a
# spinning session beside others burns the cores they need (measured: 3 sessions spinning spoke
# 8 lines in 15.0 s, only the first spinning 11.8 s).
KOKORO_THREADS = _env_int("BRAIN_KOKORO_THREADS", 0) or max(
    1, (os.cpu_count() or 2) // 2 // KOKORO_SESSIONS
)


class _KokoroPool:
    """Up to KOKORO_SESSIONS Kokoro engines, each rendering one clip at a time. A render takes
    the lowest-numbered idle engine, so a lone clip always gets the first, full-thread session
    rather than whichever narrow extra a burst returned last; or it loads a new one while under
    the cap (outside the lock, so a cold load never blocks a render on a warm engine); or it
    waits for one to come back."""

    def __init__(self) -> None:
        self._idle: list[tuple[int, Any]] = []
        # Indices loaded or loading. A new engine takes the lowest free one, so a failed load of
        # session 1 is retried as session 1, and no two engines share an index (the heap would
        # then compare engines, which don't order).
        self._used: set[int] = set()
        self._cv = threading.Condition()

    @property
    def loaded(self) -> int:
        return len(self._used)

    def acquire(self) -> Any:
        with self._cv:
            while not self._idle and len(self._used) >= KOKORO_SESSIONS:
                self._cv.wait()
            if self._idle:
                return heapq.heappop(self._idle)
            index = next(i for i in range(1, KOKORO_SESSIONS + 1) if i not in self._used)
            self._used.add(index)
        try:
            return index, _new_kokoro(index)
        except BaseException:
            with self._cv:
                self._used.discard(index)
                self._cv.notify()
            raise

    def release(self, held: tuple[int, Any]) -> None:
        with self._cv:
            heapq.heappush(self._idle, held)
            self._cv.notify()


_kokoro_pool = _KokoroPool()

# Resident misaki G2P (holds 0 or 1 — the G2P, or None once we've learned it's unavailable, so
# we don't retry the import every render). Its own load lock. `_g2p_lock` serializes ALL
# phonemizing, misaki and espeak alike: espeak-ng holds process-global state (concurrent calls
# return corrupted phonemes; kokoro-onnx 0.6.1 locks its own calls, the 0.4.7 fallback doesn't, and
# misaki's espeak fallback would sit under a different lock), and spaCy isn't documented as
# thread-safe. Only inference runs in parallel.
_g2p_holder: list[Any] = []
_g2p_load_lock = threading.Lock()
_g2p_lock = threading.Lock()

# The phase times of the render on this request's thread, for the /tts handler's X-TTS-Timing.
_render_timing = threading.local()

# Resident NeMo text normalizer (0 or 1 — the Normalizer, or None once it is known to be absent).
# Its own lock serializes normalize(): pynini's FST composition isn't documented as thread-safe and
# the server is threaded, and a sentence costs ~20-200 ms, so contention is cheap.
_tn_holder: list[Any] = []
_tn_load_lock = threading.Lock()
_tn_lock = threading.Lock()
# Where the image build compiled NeMo's English grammars; keep in step with Dockerfile.tts-stt (the
# test guards it). Compiling takes ~40 s, so a box uses NeMo only when the build left them here.
TN_CACHE_DIR = Path(os.environ.get("BRAIN_TN_CACHE_DIR", "/opt/nemo-tn"))


def tts_voices() -> list[str]:
    """Installed selectable voice ids: the curated Kokoro voices when the weights are baked, then
    the Qwen3-TTS voices while the `gufo-tts` service answers; [] when neither (read-aloud then
    falls back to the device voice). Named for the /tts/voices seam its callers use."""
    return kokoro_voices() + qwen_voices()


# --- Qwen3-TTS: the opt-in engine in the `gufo-tts` service ----------------------------------
# Qwen3-TTS 12Hz 1.7B CustomVoice on Gufo's speech server, behind llama-swap in its own service
# (deploy/gufo-tts), installed from Settings → Models. Voice ids are "qwen3-<speaker>", on the GPU.
# A "qwen3-npu-<speaker>" id was the XDNA NPU's while it was offered; the NPU needs the IOMMU on,
# which slows the chat model, so the owner dropped it (2026-12-31). Such an id, saved by a puppet, a
# persona or read-aloud, is spoken on the GPU, never on the NPU. Our text cleanup runs first, as
# for Kokoro; KOKORO_LEXICON's phonemes do not apply, since Qwen3-TTS takes text. A failed render speaks with Kokoro's default
# voice instead, so trying Qwen3 never leaves read-aloud silent.
QWEN_TTS_URL = os.environ.get("BRAIN_QWEN_TTS_URL", "").strip().rstrip("/")
QWEN_ID_PREFIX = "qwen3-"
QWEN_NPU_INFIX = "npu-"
# The checkpoint's speakers (its config's spk_id), the two native English voices first; the rest
# are native Chinese, Japanese and Korean voices that also speak English.
QWEN_SPEAKERS: tuple[str, ...] = (
    "ryan", "aiden", "vivian", "serena", "uncle_fu", "dylan", "eric", "ono_anna", "sohee",
)
# Under the api's and the wall's 30 s read on /tts, with room for the Kokoro fallback: a render
# that takes longer would reach the phone as a 503 and speak in its native voice instead. A cold
# start loads ~4.5 GB (about 2 s upstream) and a capped chunk is about a minute of speech.
QWEN_TIMEOUT_S = float(os.environ.get("BRAIN_QWEN_TTS_TIMEOUT_S", "20"))
# How long a reachability answer stands, so Settings' voice list costs one probe, not one a call.
_QWEN_PROBE_TTL_S = 30.0
# A capped chunk is about a minute of 24 kHz 16-bit speech (~3 MB); anything far past that is a
# misbehaving service, refused before it can fill this container's memory.
_QWEN_MAX_BYTES = 32 * 1024 * 1024
_qwen_probe: dict[str, float | bool] = {"at": 0.0, "up": False}
_qwen_probe_lock = threading.Lock()


def _qwen_reachable() -> bool:
    """Whether the `gufo-tts` service answers. It runs only while its weights are installed
    (deploy/gufo-tts-service.sh), so this is also "is Qwen3-TTS installed". llama-swap's own
    /health answers without loading a model."""
    if not QWEN_TTS_URL:
        return False
    with _qwen_probe_lock:
        now = time.monotonic()
        if now - float(_qwen_probe["at"]) < _QWEN_PROBE_TTL_S:
            return bool(_qwen_probe["up"])
        try:
            with urllib.request.urlopen(f"{QWEN_TTS_URL}/health", timeout=1.5) as resp:
                up = resp.status == 200
        except (OSError, ValueError):
            up = False
        _qwen_probe.update(at=now, up=up)
        return up


def qwen_voices() -> list[str]:
    """The Qwen3-TTS voice ids while the service answers; [] otherwise."""
    if not _qwen_reachable():
        return []
    return [f"{QWEN_ID_PREFIX}{s}" for s in QWEN_SPEAKERS]


def _parse_qwen_voice(voice: str) -> tuple[str, str] | None:
    """("qwen3-tts", speaker) for a Qwen3 voice id, an old NPU one included; None otherwise."""
    if not voice.startswith(QWEN_ID_PREFIX):
        return None
    name = voice[len(QWEN_ID_PREFIX) :]
    if name.startswith(QWEN_NPU_INFIX):
        name = name[len(QWEN_NPU_INFIX) :]
    return ("qwen3-tts", name) if name in QWEN_SPEAKERS else None


def _qwen_wav(
    text: str,
    model: str,
    speaker: str,
    lead_ms: int | None,
    trail_ms: int | None,
    pitch: float | None,
    chorus: bool | None,
    robot: bool | None,
    reference: tuple[str, str] | None = None,
) -> bytes | None:
    """Render `text` (already normalized) through `gufo-tts`, or None when it fails, logged.
    Gufo's server supports only speed 1.0, so read-aloud's speed control does not reach this
    engine; the effects and the padding are Kokoro's own, applied the same way. `reference` is a
    cloned voice's (base64 WAV, transcript) for the Base model, which then takes no speaker."""
    phases = _phases()
    phases["engine"] = model
    started = time.monotonic()
    request: dict[str, Any] = {
        "model": model, "input": text, "language": "english", "response_format": "wav"
    }
    if reference is None:
        request["voice"] = speaker
    else:
        request["reference_audio"], request["reference_text"] = reference
    body = json.dumps(request).encode()
    req = urllib.request.Request(
        f"{QWEN_TTS_URL}/upstream/{model}/v1/audio/speech",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=QWEN_TIMEOUT_S) as resp:
            data = resp.read(_QWEN_MAX_BYTES + 1)
        if len(data) > _QWEN_MAX_BYTES:
            raise ValueError(f"answer over {_QWEN_MAX_BYTES} bytes")
        with wave.open(io.BytesIO(data), "rb") as w:
            sample_rate = w.getframerate()
            phases["audio_s"] = round(w.getnframes() / max(sample_rate, 1), 2)
    except Exception as exc:  # noqa: BLE001 — a truncated body or a bad header is a fallback too
        # The class and the status only: an error body can echo the owner's text back.
        status = f" HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else ""
        print(f"[tts] render failed for {model}/{speaker}: {type(exc).__name__}{status}",
              file=sys.stderr)
        return None
    phases["qwen_ms"] = _ms_since(started)
    pit = max(
        -KOKORO_PITCH_MAX_ST,
        min(KOKORO_PITCH_MAX_ST, KOKORO_PITCH if pitch is None else pitch),
    )
    cho = KOKORO_CHORUS if chorus is None else chorus
    rob = KOKORO_ROBOT if robot is None else robot
    if pit or cho or rob:
        mark = time.monotonic()
        data = _apply_fx(data, sample_rate, pit, cho, rob)
        phases["fx_ms"] = _ms_since(mark)
    print(f"[tts] timing {model}/{speaker} chars={len(text)} {_timing_header()}", file=sys.stderr)
    lead = LEAD_MS if lead_ms is None else lead_ms
    trail = KOKORO_TRAIL_MS if trail_ms is None else trail_ms
    return _pad(data, lead, trail)


# Streamed Qwen3 speech (`stream=1`): Gufo sends 16-bit mono PCM at 24 kHz while it renders, so a
# player can start on the first frames instead of waiting out the whole clip.
QWEN_PCM_RATE = 24000
_STREAM_READ = 16384


def _fx_on(pitch: float | None, chorus: bool | None, robot: bool | None) -> bool:
    """Whether a render carries an effect, which needs the whole clip and so never streams."""
    pit = KOKORO_PITCH if pitch is None else pitch
    return bool(pit) or (KOKORO_CHORUS if chorus is None else bool(chorus)) or (
        KOKORO_ROBOT if robot is None else bool(robot)
    )


def _qwen_pcm(
    text: str, model: str, speaker: str, reference: tuple[str, str] | None = None
) -> Iterator[bytes] | None:
    """Gufo's PCM for `text` (already normalized) as it renders: an iterator whose first chunk has
    already arrived, or None, logged, when the render does not start, so the caller can still
    speak with Kokoro. A failure past the first chunk ends the clip early; it is logged too."""
    phases = _phases()
    phases["engine"] = model
    phases["stream"] = "1"
    started = time.monotonic()
    request: dict[str, Any] = {
        "model": model, "input": text, "language": "english", "response_format": "pcm"
    }
    if reference is None:
        request["voice"] = speaker
    else:
        request["reference_audio"], request["reference_text"] = reference
    req = urllib.request.Request(
        f"{QWEN_TTS_URL}/upstream/{model}/v1/audio/speech",
        data=json.dumps(request).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        resp = urllib.request.urlopen(req, timeout=QWEN_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 — any failed start is a Kokoro fallback
        status = f" HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else ""
        print(f"[tts] stream failed for {model}/{speaker}: {type(exc).__name__}{status}",
              file=sys.stderr)
        return None
    try:
        first = resp.read1(_STREAM_READ)
        if not first:
            raise ValueError("no audio")
    except Exception as exc:  # noqa: BLE001 — the class only: a body can echo the owner's text
        resp.close()
        print(f"[tts] stream failed for {model}/{speaker}: {type(exc).__name__}", file=sys.stderr)
        return None
    phases["first_ms"] = _ms_since(started)
    return _PcmStream(resp, first, f"{model}/{speaker}", len(text), started, phases)


# A streamed render stops after this long whatever Gufo is doing: its reads each have a timeout,
# but a render that trickled could otherwise hold the request open without end.
_STREAM_MAX_S = 180.0


class _PcmStream:
    """Gufo's frames, read as they are asked for. `close()` frees the Gufo request even when the
    frames were never read (a listener gone before the first write), which a generator's own
    `finally` cannot do, and logs the render's timing once."""

    def __init__(
        self, resp: Any, first: bytes, label: str, chars: int, started: float,
        phases: dict[str, str],
    ) -> None:
        self._resp, self._first, self._label = resp, first, label
        self._chars, self._started, self._phases = chars, started, phases
        self._total = len(first)
        self._closed = False

    def __iter__(self) -> Iterator[bytes]:
        try:
            yield self._first
            while self._total <= _QWEN_MAX_BYTES:
                if time.monotonic() - self._started > _STREAM_MAX_S:
                    raise TimeoutError("render ran too long")
                chunk = self._resp.read1(_STREAM_READ)
                if not chunk:
                    break
                self._total += len(chunk)
                yield chunk
        except Exception as exc:  # noqa: BLE001 — the clip ends where Gufo stopped
            print(f"[tts] stream cut for {self._label}: {type(exc).__name__}", file=sys.stderr)
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._resp.close()
        self._phases["qwen_ms"] = _ms_since(self._started)
        self._phases["audio_s"] = round(self._total / 2 / QWEN_PCM_RATE, 2)
        timing = " ".join(f"{k}={v}" for k, v in self._phases.items())
        print(f"[tts] timing {self._label} chars={self._chars} {timing}", file=sys.stderr)


def stream_wav_header(rate: int) -> bytes:
    """A mono 16-bit WAV header whose sizes say "unknown": a streamed clip's length is known only
    once the render ends, and players read 0xFFFFFFFF as "until the stream closes"."""
    return (
        b"RIFF" + (0xFFFFFFFF).to_bytes(4, "little") + b"WAVEfmt "
        + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
        + rate.to_bytes(4, "little") + (rate * 2).to_bytes(4, "little")
        + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
        + b"data" + (0xFFFFFFFF).to_bytes(4, "little")
    )


def _pad(wav_bytes: bytes, lead_ms: int, trail_ms: int) -> bytes:
    """Prepend `lead_ms` and append `trail_ms` of silence to a WAV (stdlib only). The lead lets a
    cold audio sink clip silence not the first word; the trail is audiobook pacing — a beat between
    clips. No-op (returns the input) when both are ≤ 0."""
    if lead_ms <= 0 and trail_ms <= 0:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as w:
            params = w.getparams()
            frames = w.readframes(w.getnframes())
        frame = params.sampwidth * params.nchannels
        lead = b"\x00" * (int(params.framerate * max(lead_ms, 0) / 1000) * frame)
        trail = b"\x00" * (int(params.framerate * max(trail_ms, 0) / 1000) * frame)
        out = io.BytesIO()
        # Set the format fields individually — NOT setparams(), which would copy a bogus nframes
        # from a streaming (placeholder-size) input header and overflow the 32-bit size on write.
        # The writer derives the real frame count from the bytes we actually write.
        with wave.open(out, "wb") as o:
            o.setnchannels(params.nchannels)
            o.setsampwidth(params.sampwidth)
            o.setframerate(params.framerate)
            o.writeframes(lead + frames + trail)
        return out.getvalue()
    except (wave.Error, OSError, EOFError, ValueError):
        return wav_bytes


def _silence_wav(ms: int) -> bytes:
    """A short mono silent WAV — the page plays it once when read-aloud activates to PRIME
    the <audio> -> sink path so the first real clip isn't clipped by the sink's cold start."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\x00\x00" * int(22050 * max(ms, 0) / 1000))
    return out.getvalue()


def _kokoro_available() -> bool:
    """True when both Kokoro weight files are baked on disk (gates listing AND render)."""
    return (KOKORO_DIR / KOKORO_MODEL).exists() and (KOKORO_DIR / KOKORO_VOICES_FILE).exists()


def kokoro_voices() -> list[str]:
    """The curated Kokoro voice ids ("kokoro-<voice>"), but only when the weights are baked — so
    a box without them lists no Kokoro voices instead of dead entries. [] otherwise."""
    if not _kokoro_available():
        return []
    return [f"{KOKORO_ID_PREFIX}{v}" for v in CURATED_KOKORO_VOICES] + [
        f"{KOKORO_ID_PREFIX}{k}" for k in KOKORO_BLENDS
    ]


def _new_kokoro(index: int) -> Any:
    """The pool's `index`-th Kokoro engine (from 1), on its own onnxruntime session (the ~310 MB
    load is the expensive step; the pool keeps it). Imported lazily — `kokoro_onnx` and
    `onnxruntime` live only in the tts-stt image, not the app/test venv."""
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    opts = ort.SessionOptions()
    if index > 1:
        opts.intra_op_num_threads = KOKORO_THREADS
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = ort.InferenceSession(
        str(KOKORO_DIR / KOKORO_MODEL), opts, providers=["CPUExecutionProvider"]
    )
    threads = "default" if index == 1 else KOKORO_THREADS
    print(
        f"[tts] Kokoro session {index} of {KOKORO_SESSIONS} loaded ({threads} threads)",
        file=sys.stderr,
    )
    return Kokoro.from_session(session, str(KOKORO_DIR / KOKORO_VOICES_FILE))


def _floats_to_wav(samples: Any, sample_rate: int) -> bytes:
    """Pack float samples in [-1, 1] into a mono 16-bit PCM WAV — stdlib only, so numpy (which
    ships inside the kokoro package) is never imported here. Clamps before scaling so a sample
    slightly past ±1 can't wrap to the opposite rail."""
    pcm = array("h", (max(-32768, min(32767, int(s * 32767))) for s in samples))
    if sys.byteorder == "big":  # WAV frames are little-endian
        pcm.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


def _pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap raw mono 16-bit little-endian PCM in a WAV header with CORRECT chunk sizes. Used to
    re-wrap ffmpeg's effect output: ffmpeg streams to a pipe and so can't seek back to fill the
    RIFF/data sizes, leaving placeholder (0xFFFFFFFF) lengths that later blow the stdlib WAV
    writer's 32-bit size fields. Emitting raw PCM from ffmpeg and wrapping it here sidesteps that."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return out.getvalue()


# Why misaki or NeMo is not in use, for /tts/health: a debug read then names the cause, where it
# was only a stderr line before.
_load_errors: dict[str, str] = {}


def _load_g2p() -> Any:
    """The resident misaki English G2P — better English than espeak (POS-based homographs,
    num2words) with an espeak fallback for OOV — loaded once. Returns None when misaki isn't
    installed or fails to load, so the caller lets Kokoro phonemize with its built-in espeak.
    Non-fatal: a misaki problem disables the upgrade, never a broken render. trf=False keeps it on
    the small en_core_web_sm spaCy model (bounded RAM)."""
    if not _g2p_holder:
        with _g2p_load_lock:
            if not _g2p_holder:
                try:
                    from misaki import en, espeak

                    fallback = espeak.EspeakFallback(british=False)
                    _g2p_holder.append(en.G2P(trf=False, british=False, fallback=fallback))
                    print("[tts] misaki G2P loaded for Kokoro", file=sys.stderr)
                except Exception as exc:  # noqa: BLE001 — misaki is optional; degrade to espeak
                    _load_errors["g2p"] = f"{type(exc).__name__}: {exc}"[:300]
                    print(
                        f"[tts] misaki G2P unavailable, Kokoro will use espeak: "
                        f"{type(exc).__name__}: {exc}",
                        file=sys.stderr,
                    )
                    _g2p_holder.append(None)
    return _g2p_holder[0]


def _load_normalizer() -> Any:
    """The resident NeMo English text normalizer, or None. It is the off-the-shelf answer to "say it
    the way a person would": it expands "Port St. John" to Saint, "Mt." and "Dr. Smith", reads
    numeric dates, money, years, units and times as speech, and is what NeMo's own TTS models are
    trained behind. Only loaded when the image build pre-compiled its grammars into
    TN_CACHE_DIR, so a box never stalls a render on a ~40 s compile. Optional and non-fatal like
    misaki: without it the regex passes in _speakable_text still run."""
    if not _tn_holder:
        with _tn_load_lock:
            if not _tn_holder:
                normalizer: Any = None
                if not any(TN_CACHE_DIR.glob("*.far")):
                    _load_errors["text_normalizer"] = f"no compiled grammars in {TN_CACHE_DIR}"
                else:
                    try:
                        from nemo_text_processing.text_normalization.normalize import Normalizer

                        # It logs an INFO line for most sentences it can't post-process.
                        logging.getLogger("NeMo-text-processing").setLevel(logging.WARNING)

                        normalizer = Normalizer(
                            input_case="cased", lang="en", cache_dir=str(TN_CACHE_DIR)
                        )
                        print("[tts] NeMo text normalizer loaded", file=sys.stderr)
                    except Exception as exc:  # noqa: BLE001 — optional; regex passes still run
                        _load_errors["text_normalizer"] = f"{type(exc).__name__}: {exc}"[:300]
                        print(f"[tts] NeMo text normalizer unavailable: "
                              f"{type(exc).__name__}: {exc}", file=sys.stderr)
                _tn_holder.append(normalizer)
    return _tn_holder[0]


def _normalize_text(text: str) -> str:
    """Run NeMo over `text` one sentence at a time (its cost grows with input length, and a sentence
    is its unit anyway). Any failure keeps the text as it was: a normalizer hiccup must never cost a
    clip. Text already in words (the PWA normalizes before sending) passes through unchanged."""
    normalizer = _load_normalizer()
    if normalizer is None or not text.strip():
        return text
    try:
        with _tn_lock:
            # Line by line, so a wall heading's line break still reaches the voice as a break.
            return "\n".join(
                " ".join(
                    normalizer.normalize(p, punct_post_process=True)
                    for p in normalizer.split_text_into_sentences(line)
                )
                if line.strip()
                else line
                for line in text.split("\n")
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[tts] text normalize failed, reading it as written: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return text


def _apply_lexicon(text: str) -> str:
    """Wrap each KOKORO_LEXICON word in misaki's inline override "[word](/phonemes/)" so the G2P
    speaks it our way. No-op when the lexicon is empty (the default) — misaki+espeak handle the
    rest. Only meaningful on the misaki path (espeak can't read the markup)."""
    if not KOKORO_LEXICON:
        return text
    alternation = "|".join(re.escape(w) for w in KOKORO_LEXICON)
    pattern = re.compile(rf"\b(?:{alternation})\b", re.IGNORECASE)
    return pattern.sub(
        lambda m: (
            f"[{m.group(0)}](/{KOKORO_LEXICON[m.group(0).lower()]}/)"
            if m.group(0).lower() in KOKORO_LEXICON
            else m.group(0)
        ),
        text,
    )


def _blend_style(kokoro: Any, blend: tuple[tuple[str, float], ...]) -> Any:
    """Weighted average of named Kokoro voice style matrices → a blended voice style, passed to
    create() as an array (which indexes it by token length exactly like a named voice). numpy-free
    here — the style arrays' own * / + operators do the work, so this module stays out of numpy."""
    style: Any = None
    for vname, weight in blend:
        contrib = kokoro.get_voice_style(vname) * weight
        style = contrib if style is None else style + contrib
    return style


def _pitch_stage(sample_rate: int, ratio: float) -> str:
    """The ffmpeg pitch-shift-without-tempo-change sub-chain for a frequency `ratio`: asetrate
    reinterprets the samples at a new rate (pitch AND tempo up), aresample restores the file rate,
    atempo undoes the tempo change — leaving only the pitch move, duration unchanged."""
    return f"asetrate={int(round(sample_rate * ratio))},aresample={sample_rate},atempo={1.0 / ratio:.6f}"


def _apply_fx(
    wav: bytes, sample_rate: int, semitones: float, chorus: bool, robot: bool
) -> bytes:
    """Apply the optional post-render audio effects in ONE ffmpeg pass (ffmpeg is bundled in the
    tts-stt base image): a pitch shift, a chorus, and/or a robot voice. Pitch uses the asetrate →
    aresample → atempo chain (pitch only, duration unchanged; a single atempo spans 0.5–2.0 = ±12
    semitones, the caller's clamp). Chorus is a fixed two-voice thickener. Robot is a whole
    character: a slight pitch-up + metallic echo + telephone band-pass + formant bump + gain.
    NON-FATAL: on any failure the original audio is returned — an effect is a nicety, never a
    reason to drop a clip. Callers skip this entirely when no effect is active, so the dry path
    never spawns ffmpeg."""
    stages: list[str] = []
    if semitones:
        stages.append(_pitch_stage(sample_rate, 2.0 ** (semitones / 12.0)))
    if chorus:
        stages.append(_CHORUS_FILTER)
    if robot:
        stages.append(f"{_pitch_stage(sample_rate, _ROBOT_PITCH_RATIO)},{_ROBOT_TAIL}")
    if not stages:
        return wav
    try:
        # Output RAW mono PCM (not -f wav): ffmpeg can't seek a pipe, so a piped WAV carries
        # placeholder chunk sizes that later overflow the stdlib WAV writer. Re-wrap the PCM here
        # with correct sizes. Force the input's rate + mono so the wrapper's header matches.
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0",
             "-af", ",".join(stages), "-f", "s16le", "-acodec", "pcm_s16le",
             "-ac", "1", "-ar", str(sample_rate), "pipe:1"],
            input=wav, capture_output=True, timeout=30, check=True,
        )
        return _pcm_to_wav(proc.stdout, sample_rate) if proc.stdout else wav
    except Exception as exc:  # noqa: BLE001 — an fx hiccup degrades to the dry clip, not silence
        print(f"[tts] audio-fx failed (pitch {semitones:+.2f} st, chorus={chorus}, robot={robot}), "
              f"using dry audio: {type(exc).__name__}: {exc}", file=sys.stderr)
        return wav


def _ms_since(mark: float) -> int:
    return int((time.monotonic() - mark) * 1000)


def _phases() -> dict[str, Any]:
    """This thread's render timing, started fresh by tts_wav for each request."""
    phases = getattr(_render_timing, "phases", None)
    if phases is None:
        phases = _render_timing.phases = {}
    return phases


def _timing_header() -> str:
    """This thread's last render as `key=value` pairs: the log line and the X-TTS-Timing header."""
    return " ".join(f"{k}={v}" for k, v in _phases().items())


def _kokoro_wav(
    text: str,
    voice_id: str,
    lead_ms: int | None,
    speed: float | None = None,
    trail_ms: int | None = None,
    pitch: float | None = None,
    chorus: bool | None = None,
    robot: bool | None = None,
) -> bytes | None:
    """Render `text` with a pooled Kokoro engine for a "kokoro-<voice>" id (already normalized by
    tts_wav to a valid id, so an unknown name never reaches the engine). None (→ device native)
    when Kokoro isn't baked or synth fails — every None path logs. Each engine renders one clip at
    a time; renders on other threads take other engines, and only phonemizing is serialized. `speed`/`trail_ms` default to the KOKORO_SPEED/TRAIL_MS env (audiobook
    pacing); `speed` is clamped here, `trail_ms` is bounded by the /tts handler / env. `pitch`
    (semitones, default KOKORO_PITCH) and `chorus` (default KOKORO_CHORUS) are post-render ffmpeg
    effects; pitch is clamped here and both are skipped when off (no ffmpeg on the dry path).
    Every render logs one `[tts] timing` line of its phases, so a slow narration shows where its
    time went in `logs tts-stt`."""
    name = voice_id[len(KOKORO_ID_PREFIX) :]
    spd = max(0.5, min(2.0, KOKORO_SPEED if speed is None else speed))
    pit = max(
        -KOKORO_PITCH_MAX_ST,
        min(KOKORO_PITCH_MAX_ST, KOKORO_PITCH if pitch is None else pitch),
    )
    cho = KOKORO_CHORUS if chorus is None else chorus
    rob = KOKORO_ROBOT if robot is None else robot
    if not _kokoro_available():
        print(f"[tts] render failed for {voice_id!r}: kokoro not installed", file=sys.stderr)
        return None
    if _tts_debug[0]:
        print(f"[tts] rendering {voice_id!r} -> kokoro voice={name} ({len(text)} chars)",
              file=sys.stderr)
    phases = _phases()
    started = time.monotonic()
    try:
        g2p = _load_g2p()  # None → let Kokoro phonemize with its built-in espeak
        phonemes: str | None = None
        if g2p is not None:
            mark = time.monotonic()
            try:
                with _g2p_lock:
                    phonemes, _tokens = g2p(_apply_lexicon(text))
            except Exception as exc:  # noqa: BLE001 — a G2P hiccup degrades to espeak, not silence
                print(f"[tts] misaki phonemize failed for {voice_id!r}, using espeak: "
                      f"{type(exc).__name__}: {exc}", file=sys.stderr)
            phases["g2p_ms"] = _ms_since(mark)
        mark = time.monotonic()
        held = _kokoro_pool.acquire()
        try:
            phases["wait_ms"] = _ms_since(mark)
            kokoro = held[1]
            mark = time.monotonic()
            # A blend id resolves to a computed style array; a normal voice passes its name.
            blend = KOKORO_BLENDS.get(name)
            voice_arg: Any = _blend_style(kokoro, blend) if blend else name
            samples: Any = None
            if phonemes is not None:
                try:
                    samples, sample_rate = kokoro.create(
                        phonemes, voice=voice_arg, speed=spd, is_phonemes=True
                    )
                except Exception as exc:  # noqa: BLE001 — degrade to espeak, not silence
                    print(f"[tts] misaki phonemes failed to render for {voice_id!r}, using "
                          f"espeak: {type(exc).__name__}: {exc}", file=sys.stderr)
            if samples is None:  # no misaki, or it just failed — Kokoro's own espeak
                with _g2p_lock:
                    spoken = kokoro.tokenizer.phonemize(text, "en-us")
                samples, sample_rate = kokoro.create(
                    spoken, voice=voice_arg, speed=spd, is_phonemes=True
                )
            phases["synth_ms"] = _ms_since(mark)
        finally:
            _kokoro_pool.release(held)
        data = _floats_to_wav(samples, int(sample_rate))
        phases["audio_s"] = round(len(samples) / int(sample_rate), 2)
        if pit or cho or rob:  # a post-render effect is active — one ffmpeg pass (with speed)
            mark = time.monotonic()
            data = _apply_fx(data, int(sample_rate), pit, cho, rob)
            phases["fx_ms"] = _ms_since(mark)
    except Exception as exc:  # noqa: BLE001 — any synth failure must surface, not crash the server
        print(f"[tts] render failed for {voice_id!r} (kokoro): {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return None
    phases["kokoro_ms"] = _ms_since(started)
    print(f"[tts] timing {voice_id} chars={len(text)} {_timing_header()}", file=sys.stderr)
    lead = LEAD_MS if lead_ms is None else lead_ms
    trail = KOKORO_TRAIL_MS if trail_ms is None else trail_ms
    return _pad(data, lead, trail)


def tts_health() -> dict[str, Any]:
    """A readiness snapshot the app surfaces so a SILENT espeak fallback is visible, not guessed.
    Kokoro phonemizes through misaki when its spaCy G2P loaded, else through kokoro-onnx's built-in
    espeak — and the KOKORO_LEXICON phoneme overrides apply ONLY on the misaki path, so an espeak
    fallback silently un-fixes every seeded word (e.g. "Titusville"). `g2p` is "unavailable" when
    Kokoro isn't baked at all, else "misaki"/"espeak" for what a render WOULD use right now. Loading
    the G2P is the same lazy, cached, non-fatal step a first Kokoro render triggers, so hitting this
    also pre-warms misaki."""
    kokoro = _kokoro_available()
    g2p = "unavailable"
    if kokoro:
        g2p = "misaki" if _load_g2p() is not None else "espeak"
    return {
        "kokoro_available": kokoro,
        "g2p": g2p,
        "lexicon_entries": len(KOKORO_LEXICON),
        "text_normalizer": "nemo" if _load_normalizer() is not None else "regex",
        # Why each is off, when it is: the exception, or the build step that left nothing.
        "load_errors": dict(_load_errors),
        "voice_count": len(tts_voices()),
        "qwen_tts": {"configured": bool(QWEN_TTS_URL), "reachable": _qwen_reachable()},
        "kokoro_sessions": {
            "loaded": _kokoro_pool.loaded,
            "max": KOKORO_SESSIONS,
            "extra_threads": KOKORO_THREADS,
        },
        "tagger_available": _tagger_available(),
        "aligner_available": aligner_available(),
        "matte_available": matte_available(),
        "voiceprint_available": voiceprint is not None and voiceprint.available(),
        **stt_parakeet.health(),
        **stt_live.health(),
    }


# --- Speakable-text normalization (runs before Kokoro phonemizes) ---------------------------
# Expands symbols/abbreviations an answer writes tersely but a voice should SPEAK in full. Distinct
# from KOKORO_LEXICON (which fixes single-word PHONEMES on the misaki path only): these are plain
# text rewrites, so both engines benefit. Extend the maps below to cover a new symbol/abbreviation.

# Curly "smart" quotes -> ASCII. misaki mis-tokenizes a contraction/possessive written with a curly
# apostrophe (U+2019): "Here's" phonemizes as "here ess" (the clitic 's' becomes the LETTER name),
# where a straight ' reads as the "-z" contraction. Some words (it's/today's) survive in misaki's
# lexicon and some don't, so normalize unconditionally — every downstream rule and BOTH engines
# (misaki + espeak) then see plain quotes. This is the single chokepoint all render text passes
# through, so it fixes the PWA and wall paths alike. Doubles are folded too (harmless, same intent).
_SMART_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})

# US Postal state codes -> spoken name, applied ONLY in the "City, ST" shape (a comma + a
# Capitalized word before the code) so a bare "IN"/"OR"/"ME" — real English words — is never
# touched outside that location signal. Heuristic, not perfect: "Yes, OK" would expand too; the
# comma+Capitalized-word gate keeps false positives rare in answer text.
_STATE_NAMES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "D.C.",
}

# 16-point compass. The 2- and 3-letter codes are essentially never non-compass in an answer, so
# they expand wherever they stand alone; bare N/S/E/W are ambiguous (grades, initials) so those
# expand only right after "from"/"the" — how a wind reading reads ("from the W").
_COMPASS: dict[str, str] = {
    "NNE": "north northeast", "ENE": "east northeast", "ESE": "east southeast",
    "SSE": "south southeast", "SSW": "south southwest", "WSW": "west southwest",
    "WNW": "west northwest", "NNW": "north northwest",
    "NE": "northeast", "SE": "southeast", "SW": "southwest", "NW": "northwest",
}
_CARDINAL: dict[str, str] = {"N": "north", "S": "south", "E": "east", "W": "west"}

# Degree units ("94 °F" / "94°F" -> "94 degrees Fahrenheit"; a lone "°" -> "degrees") and wind
# speeds ("4 mph" -> "4 miles per hour").
_DEGREE_UNITS: dict[str, str] = {"F": "Fahrenheit", "C": "Celsius", "K": "Kelvin"}
_SPEED_UNITS: dict[str, str] = {"mph": "miles per hour", "kph": "kilometers per hour",
                                "kmh": "kilometers per hour"}

_DEGREE_RE = re.compile(r"°\s*([FCK])\b")
# City word + comma + spaces captured as group 1 (kept verbatim), the code as group 2.
_STATE_RE = re.compile(
    r"([A-Z][A-Za-z.'\-]*,[ \t]+)(" + "|".join(_STATE_NAMES) + r")(?=[\s.,;:!?)]|$)"
)
_SPEED_RE = re.compile(r"\b(mph|km/?h|kph)\b", re.IGNORECASE)
# Distance "mi" -> "miles", gated to a preceding number ("40 mi" -> "40 miles") so the word is
# never invented from a stray "mi". Only the wall reaches this with digits intact; the PWA already
# expands it in speakable.js before the box sees it.
_DISTANCE_RE = re.compile(r"\b(\d[\d,]*(?:\.\d+)?)\s*mi\b")
# 3-letter codes first so "SSW" matches whole, not as "S" + "SW".
_COMPASS_RE = re.compile(r"\b(" + "|".join(sorted(_COMPASS, key=len, reverse=True)) + r")\b")
_CARDINAL_RE = re.compile(r"\b([Ff]rom|[Tt]he)\s+([NSEW])\b")
# Dotted initialisms ("U.S.", "U.K.", "D.C.") -> spaced letters ("U S"), so their interior periods
# aren't read as a sentence end (the obnoxious pause) and don't split a clip. Uppercase, >=2 groups;
# runs BEFORE the name-initial + acronym passes. The PWA's speakable.js does this too — here it
# serves the wall (which sends "U.S." intact through its own mdToPlain).
_DOTTED_INITIALISM_RE = re.compile(r"\b(?:[A-Z]\.){2,}")
# A single-letter name initial ("Dennis E. Taylor") followed by a capitalized word: drop the period
# so espeak doesn't read it as a sentence end (a long pause). The dotted initialisms above are
# already collapsed. The PWA's speakable.js does this too; here it serves the wall.
_INITIAL_RE = re.compile(r"(?<!\.)\b([A-Z])\.(?=\s+[A-Z])")
# Relations whose glyphs read badly or drop silently (inverting a sentence's meaning) -> words.
# Composite forms before the bare < / >. The box doesn't verbalize numbers, so operands stay digits
# for misaki. Mirrors speakable.js's SYMBOL_WORDS inequality block for the wall path.
_RELATION_SUBS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\s*(?:<=|≤)\s*"), " less than or equal to "),
    (re.compile(r"\s*(?:>=|≥)\s*"), " greater than or equal to "),
    (re.compile(r"\s*(?:!=|≠)\s*"), " not equal to "),
    (re.compile(r"\s*±\s*"), " plus or minus "),
    (re.compile(r"\s*<\s*"), " less than "),
    (re.compile(r"\s*>\s*"), " greater than "),
)

# Acronyms/initialisms read as letters ("ORFS" -> "O R F S", "AI" stays 2-letter and is left alone).
# A standalone run of 3-5 uppercase letters, EXCEPT ones said as a word (NASA), common roman numerals
# (VII), or all-caps words used for emphasis/dialogue (STOP) — those are stoplisted. 2-letter runs are
# left alone (too many are ordinary words/codes: IN, US, OK, NO). Heuristic — extend the stoplist by
# ear. Runs LAST so compass/state codes (SSW, FL) are already words before this sees them.
_SPOKEN_ACRONYMS = frozenset({
    "NASA", "NATO", "RADAR", "LASER", "SCUBA", "SONAR", "ASCII", "AWOL",
    "YES", "HEY", "WOW", "NOW", "STOP", "HELP", "WAIT", "OKAY", "HELLO", "DAMN",
    "III", "VII", "VIII", "XII", "XIII", "XIV", "XVI", "XVII", "XVIII", "XIX",
})
_ACRONYM_RE = re.compile(r"\b([A-Z]{3,5})\b")

# Dates: "July 10, 2026" / "July 10 2026" / "July 10th" -> "July tenth, twenty twenty six". Spelled
# out here so BOTH engines say the day as an ORDINAL and the year in speech style, which neither
# number reader does on its own (misaki/espeak would say "ten" and "two thousand twenty-six").
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
_CARD_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
              "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
              "eighteen", "nineteen")
_TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy", 8: "eighty",
         9: "ninety"}
_ORD_ONES = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth",
             7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth",
             13: "thirteenth", 14: "fourteenth", 15: "fifteenth", 16: "sixteenth",
             17: "seventeenth", 18: "eighteenth", 19: "nineteenth", 20: "twentieth", 30: "thirtieth"}
# "Dec 31" / "Sept. 5" too: a model reply writes the short month as often as the long one, and
# both voices otherwise say the letters ("deck thirty one").
_MONTH_ABBREVS = {"Jan": "January", "Feb": "February", "Mar": "March", "Apr": "April",
                  "Jun": "June", "Jul": "July", "Aug": "August", "Sept": "September",
                  "Sep": "September", "Oct": "October", "Nov": "November", "Dec": "December"}
# Bare "Jan" is also a name ("I met Jan 3 times"), so without its period it needs a date's shape
# after the day. A day range ("Dec 24–26") reads "December twenty fourth to twenty sixth".
_DATE_RE = re.compile(
    r"\b(" + "|".join(_MONTHS) + r"|Jan\.|(?:" + "|".join(a for a in _MONTH_ABBREVS if a != "Jan")
    + r")\.?|Jan(?=\s+\d{1,2}(?:st|nd|rd|th)?(?:\s?[-–]\s?\d{1,2})?(?:[,.;:!?)]|\s+\d{4}\b|$)))"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:\s?[-–]\s?(\d{1,2})(?:st|nd|rd|th)?)?(?:,?\s+(\d{4}))?\b"
)


def _two_digit_words(n: int) -> str:
    """Cardinal words for 0-99 ("26" -> "twenty six")."""
    if n < 20:
        return _CARD_ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (f" {_CARD_ONES[ones]}" if ones else "")


def _ordinal_day(n: int) -> str:
    """Ordinal words for a day 1-31 ("10" -> "tenth", "21" -> "twenty first")."""
    if n in _ORD_ONES:
        return _ORD_ONES[n]
    tens, ones = divmod(n, 10)
    return f"{_TENS[tens]} {_ORD_ONES[ones]}"


def _year_words(y: int) -> str:
    """A 4-digit year in speech style: 2026 -> "twenty twenty six", 1999 -> "nineteen ninety nine",
    2000 -> "two thousand", 2005 -> "two thousand five", 1905 -> "nineteen oh five"."""
    hi, lo = divmod(y, 100)
    if lo == 0:
        return f"{_two_digit_words(y // 1000)} thousand" if y % 1000 == 0 else \
            f"{_two_digit_words(hi)} hundred"
    if lo < 10:
        return f"two thousand {_CARD_ONES[lo]}" if 2000 <= y < 2010 else \
            f"{_two_digit_words(hi)} oh {_CARD_ONES[lo]}"
    return f"{_two_digit_words(hi)} {_two_digit_words(lo)}"


def _date_sub(m: "re.Match[str]") -> str:
    day = int(m.group(2))
    end = int(m.group(3)) if m.group(3) else None
    if not 1 <= day <= 31:  # not a day-of-month — leave the text untouched
        return m.group(0)
    if end is not None and not day < end <= 31:
        return m.group(0)
    month = m.group(1).rstrip(".")
    out = f"{_MONTH_ABBREVS.get(month, month)} {_ordinal_day(day)}"
    if end is not None:
        out += f" to {_ordinal_day(end)}"
    return f"{out}, {_year_words(int(m.group(4)))}" if m.group(4) else out


# Links and email: a voice should say where, not spell the path. NeMo would read a URL out
# character by character ("slash STORY slash NEWS slash two zero two six"), so these run first and
# leave only the host in words. Bare domains need a well-known TLD so "speakable.js" never matches.
_URL_RE = re.compile(r"\bhttps?://(?:www\.)?([^/\s)\]]+)[^\s)\]]*", re.IGNORECASE)
_WWW_RE = re.compile(r"\bwww\.([^/\s)\]]+)[^\s)\]]*", re.IGNORECASE)
_EMAIL_RE = re.compile(r"(?<![\w.+-])([\w.+-]+)@((?:[a-z0-9-]+\.)+[a-z]{2,})\b", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(
    r"(?<![@\w./-])((?:[a-z0-9-]+\.)+(?:com|org|net|edu|gov|io|ai|dev|app|info|co|us|uk|tv))\b"
    r"(?:/[^\s)\]]*)?",
    re.IGNORECASE,
)
# "$12k" / "$2.5M" / "$3bn": spelled out so neither NeMo ("dollar twelve k") nor misaki misreads it.
_MONEY_SUFFIX_RE = re.compile(r"\$\s?(\d+(?:\.\d+)?)(bn|[kKmMbBtT])\b")
_MONEY_MAGNITUDES = {"k": "thousand", "m": "million", "b": "billion", "bn": "billion",
                     "t": "trillion"}
# A number range ("25–40%", "$5–10", "3–5 days"): the dash goes silent in both voices, so it
# becomes "to", with the unit carried to each end for the readers after it. A closed-up hyphen
# counts only beside a unit, since "2026-08-10" and "555-1234" are not ranges.
_NUM = r"\d[\d,]*(?:\.\d+)?"
_RANGE_RE = re.compile(
    rf"(?<![\w.])([$€£¥]?)({_NUM})((?:bn|[kKmMbBtT])\b)?(%?)(-| ?– ?)([$€£¥]?)({_NUM})"
    r"(?:\s+(trillion|billion|million|thousand)\b|((?:bn|[kKmMbBtT])\b))?(%?)(?![\d-])"
)


def _range_sub(m: re.Match[str]) -> str:
    cur1, a, mag1, pct1, dash, cur2, b, word, mag2, pct2 = m.groups()
    cur, mag, pct = cur1 or cur2, mag2 or mag1, pct2 or pct1
    if dash == "-" and not (cur or pct):
        return m.group(0)
    if pct:
        return f"{a} to {b} percent"
    if not cur:
        return f"{a}{mag or ''} to {b}{mag or ''}{f' {word}' if word else ''}"
    if re.search(r"\.\d\d$", a) or re.search(r"\.\d\d$", b):
        # A price with cents stays a price at each end, for the readers' dollars-and-cents.
        return f"{cur}{a} to {cur}{b}"
    magnitude = word or (_MONEY_MAGNITUDES[mag.lower()] if mag else "")
    unit = {"$": "dollars", "€": "euros", "£": "pounds", "¥": "yen"}[cur]
    return f"{a} to {b}{f' {magnitude}' if magnitude else ''} {unit}"


# US numeric date with a 4-digit year ("3/14/2025"); without a year it could be a fraction.
_NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
# Version strings ("0.6.1", "v1.0") in words before NeMo, which reads "0.6.1" as "zero. six point
# one" and puts a sentence break inside the number.
_VERSION_RE = re.compile(r"\b(v)?(\d{1,2}(?:\.\d{1,2}){2,})\b|\bv(\d{1,2}\.\d{1,2})\b")
# A street suffix after a Capitalized name and NOT before another Capitalized word: "Baker St." is
# Street, "Elm Dr." is Drive. "Port St. John" / "Dr. Smith" are left for NeMo (Saint, doctor).
_STREET_SUFFIXES = {"St": "Street", "Dr": "Drive", "Ave": "Avenue", "Rd": "Road",
                    "Blvd": "Boulevard", "Ln": "Lane"}
_STREET_RE = re.compile(
    r"\b([A-Z][a-z]+) (" + "|".join(_STREET_SUFFIXES) + r")\.(?!\s+[A-Z][a-z])"
)
# NeMo reads these literally ("hash forty two", "fine.e.g.", "Bleepbloop underscore City").
_LATIN_SUBS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\be\.g\.,?", re.IGNORECASE), "for example,"),
    (re.compile(r"\bi\.e\.,?", re.IGNORECASE), "that is,"),
)
_NUMBER_SIGN_RE = re.compile(r"#(?=\d)")
_SNAKE_RE = re.compile(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])")


def _version_sub(m: re.Match[str]) -> str:
    parts = (m.group(2) or m.group(3)).split(".")
    said = " point ".join(_two_digit_words(int(p)) for p in parts)
    return f"version {said}" if (m.group(1) or m.group(3)) else said


def _host_words(host: str) -> str:
    # A host-only link swallows the sentence's own punctuation ("example.com,"); _link_sub puts it
    # back once, so it must not also be read as part of the host.
    return " dot ".join(p for p in re.sub(r"[.,;:!?]+$", "", host).split(".") if p)


def _link_sub(m: re.Match[str]) -> str:
    # A sentence-ending "." or "," the path pattern swallowed goes back after the spoken host.
    tail = re.search(r"[.,;:!?]+$", m.group(0))
    return _host_words(m.group(1)) + (tail.group(0) if tail else "")


def _numeric_date_sub(m: re.Match[str]) -> str:
    month, day = int(m.group(1)), int(m.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return m.group(0)
    return f"{_MONTHS[month - 1]} {_ordinal_day(day)}, {_year_words(int(m.group(3)))}"


def _speakable_text(text: str) -> str:
    """Rewrite terse symbols/abbreviations to their spoken words before phonemizing. Ordered so a
    state ("Omaha, NE") is expanded before the compass pass could read its "NE" as "northeast"."""
    text = text.translate(_SMART_QUOTES)  # curly ’ → ' so misaki reads "Here’s", not "here ess"
    text = _URL_RE.sub(_link_sub, text)
    text = _WWW_RE.sub(_link_sub, text)
    text = _EMAIL_RE.sub(lambda m: f"{m.group(1)} at {_host_words(m.group(2))}", text)
    text = _BARE_DOMAIN_RE.sub(_link_sub, text)
    text = _DATE_RE.sub(_date_sub, text)  # before ranges, which would take a day range's dash
    text = _RANGE_RE.sub(_range_sub, text)
    text = _MONEY_SUFFIX_RE.sub(
        lambda m: f"{m.group(1)} {_MONEY_MAGNITUDES[m.group(2).lower()]} dollars", text
    )
    text = _NUMERIC_DATE_RE.sub(_numeric_date_sub, text)
    text = _VERSION_RE.sub(_version_sub, text)
    text = _STREET_RE.sub(lambda m: f"{m.group(1)} {_STREET_SUFFIXES[m.group(2)]}", text)
    for pat, word in _LATIN_SUBS:
        text = pat.sub(word, text)
    text = _NUMBER_SIGN_RE.sub("number ", text)
    text = _SNAKE_RE.sub(" ", text)
    text = _DEGREE_RE.sub(lambda m: f" degrees {_DEGREE_UNITS[m.group(1)]}", text)
    text = text.replace("°", " degrees")
    text = _STATE_RE.sub(lambda m: m.group(1) + _STATE_NAMES[m.group(2)], text)
    text = _SPEED_RE.sub(lambda m: _SPEED_UNITS[m.group(1).lower().replace("/", "")], text)
    text = _DISTANCE_RE.sub(r"\1 miles", text)
    text = _COMPASS_RE.sub(lambda m: _COMPASS[m.group(1)], text)
    text = _CARDINAL_RE.sub(lambda m: f"{m.group(1)} {_CARDINAL[m.group(2)]}", text)
    text = _DOTTED_INITIALISM_RE.sub(lambda m: m.group(0).replace(".", " ").strip(), text)
    text = _INITIAL_RE.sub(r"\1", text)
    text = _ACRONYM_RE.sub(
        lambda m: m.group(1) if m.group(1) in _SPOKEN_ACRONYMS else " ".join(m.group(1)), text
    )
    for pat, word in _RELATION_SUBS:
        text = pat.sub(word, text)
    return re.sub(r"[ \t]{2,}", " ", text)  # collapse a double space an expansion left behind


def _resolve_kokoro_voice(voice: str) -> str:
    """Normalize a requested voice id to a valid "kokoro-<voice>" id, so a stale/blank/unknown id
    (e.g. an old piper id still stored on a client) renders in the default voice instead of a silent
    engine error. A bare or unprefixed id is treated as the default; an unknown Kokoro name likewise
    falls back — the exposed roster (kokoro_voices) is the finite valid set."""
    default = f"{KOKORO_ID_PREFIX}{CURATED_KOKORO_VOICES[0]}"
    if not voice.startswith(KOKORO_ID_PREFIX):
        return default
    name = voice[len(KOKORO_ID_PREFIX) :]
    return voice if (name in CURATED_KOKORO_VOICES or name in KOKORO_BLENDS) else default


def tts_wav(
    text: str,
    voice: str,
    lead_ms: int | None = None,
    speed: float | None = None,
    trail_ms: int | None = None,
    pitch: float | None = None,
    chorus: bool | None = None,
    robot: bool | None = None,
) -> bytes | None:
    out = tts_render(text, voice, lead_ms, speed, trail_ms, pitch, chorus, robot)
    return out if out is None or isinstance(out, bytes) else b"".join(out)


def tts_render(
    text: str,
    voice: str,
    lead_ms: int | None = None,
    speed: float | None = None,
    trail_ms: int | None = None,
    pitch: float | None = None,
    chorus: bool | None = None,
    robot: bool | None = None,
    stream: bool = False,
) -> bytes | Iterator[bytes] | None:
    """Render `text` to a WAV in the requested Kokoro `voice` and return the audio. `voice` is
    normalized to a valid "kokoro-<voice>" id (a stale/unknown id falls back to the default voice)
    so a bad id never traverses to a wrong render. None when Kokoro isn't provisioned or the render
    fails; every None path is logged (a silent None degrades the reply to the device's native
    voice). `speed`/`trail_ms`/`pitch`/`chorus`/`robot` are the pacing + effect controls (all
    env-defaulted, with a per-request override, clamped/handled in _kokoro_wav / the /tts handler)."""
    # Our own rules first (links, "City, ST", compass, dotted initialisms), then NeMo for the long
    # tail: abbreviations, dates, money, years and units.
    _render_timing.phases = {}
    mark = time.monotonic()
    text = _normalize_text(_speakable_text(text))
    _phases()["normalize_ms"] = _ms_since(mark)
    qwen = _parse_qwen_voice(voice)
    if qwen is not None and QWEN_TTS_URL:
        # `stream` returns Gufo's PCM as it renders (QWEN_PCM_RATE, no padding: the caller adds
        # it), for a Qwen3 voice with no effect; everything else is one whole WAV.
        if stream and not _fx_on(pitch, chorus, robot):
            pcm = _qwen_pcm(text, *qwen)
            if pcm is not None:
                return pcm
        else:
            wav = _qwen_wav(text, *qwen, lead_ms, trail_ms, pitch, chorus, robot)
            if wav is not None:
                return wav
        _phases()["engine"] = "kokoro"
        _phases()["fallback"] = voice
        print(f"[tts] {voice!r} unavailable, speaking with Kokoro's default voice", file=sys.stderr)
    return _kokoro_wav(
        text, _resolve_kokoro_voice(voice), lead_ms, speed, trail_ms, pitch, chorus, robot
    )


# A cloned voice's recording, as the api sends it (app.voice_clones caps it at 1.5 MB and 30 s;
# the PWA sends 16 kHz mono PCM16, under 1 MB), and its transcript. 2 MiB of base64 holds 1.57 MB.
CLONE_MAX_B64 = 2 * 1024 * 1024
CLONE_MAX_TEXT = 1000
QWEN_CLONE_MODEL = "qwen3-tts-base"


def clone_wav(
    text: str,
    npu: bool,
    reference_audio: str,
    reference_text: str,
    lead_ms: int | None = None,
    trail_ms: int | None = None,
    pitch: float | None = None,
    chorus: bool | None = None,
    robot: bool | None = None,
    stream: bool = False,
) -> bytes | Iterator[bytes] | None:
    """Render `text` in a voice cloned from `reference_audio` (base64 WAV) on Qwen3-TTS Base, or
    Kokoro's default voice when that fails, as tts_wav falls back for the named Qwen3 voices.
    None only when Kokoro fails too. `stream` is tts_render's: PCM as Gufo renders it."""
    _render_timing.phases = {}
    mark = time.monotonic()
    text = _normalize_text(_speakable_text(text))
    _phases()["normalize_ms"] = _ms_since(mark)
    # `npu` is still taken from an older api, and ignored: every clone speaks on the GPU.
    del npu
    model = QWEN_CLONE_MODEL
    if QWEN_TTS_URL and stream and not _fx_on(pitch, chorus, robot):
        pcm = _qwen_pcm(text, model, "clone", reference=(reference_audio, reference_text))
        if pcm is not None:
            return pcm
    elif QWEN_TTS_URL:
        wav = _qwen_wav(
            text, model, "clone", lead_ms, trail_ms, pitch, chorus, robot,
            reference=(reference_audio, reference_text),
        )
        if wav is not None:
            return wav
    _phases()["engine"] = "kokoro"
    _phases()["fallback"] = model
    print(f"[tts] cloned voice on {model} unavailable, speaking with Kokoro", file=sys.stderr)
    return _kokoro_wav(text, _resolve_kokoro_voice(""), lead_ms, None, trail_ms, pitch, chorus,
                       robot)


def parse_clone_request(raw: bytes) -> dict[str, Any] | None:
    """The /tts/clone body's fields, bounded and typed, or None when it is not a valid request."""
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    text, audio, ref_text = body.get("text"), body.get("reference_audio"), body.get("reference_text")
    if not (isinstance(text, str) and isinstance(audio, str) and isinstance(ref_text, str)):
        return None
    text, ref_text = text[:TTS_CHUNK_CAP], ref_text[:CLONE_MAX_TEXT]
    if not text.strip() or not audio or len(audio) > CLONE_MAX_B64 or not ref_text.strip():
        return None

    def num(key: str, lo: float, hi: float, cast: Any) -> Any:
        v = body.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return cast(max(lo, min(hi, v)))

    def flag(key: str) -> bool | None:
        v = body.get(key)
        return v if isinstance(v, bool) else None

    return {
        "text": text,
        "npu": body.get("npu") is True,
        "reference_audio": audio,
        "reference_text": ref_text,
        "lead_ms": num("lead", 0, 2000, int),
        "trail_ms": num("trail", 0, 3000, int),
        "pitch": num("pitch", -KOKORO_PITCH_MAX_ST, KOKORO_PITCH_MAX_ST, float),
        "chorus": flag("chorus"),
        "robot": flag("robot"),
        "stream": body.get("stream") is True,
    }


# --- Qwen3-TTS VoiceDesign: a voice made from a description -------------------------------
# VoiceDesign speaks in a voice it invents from a few words ("an old man with a deep, slow
# voice"), but each render invents it afresh, so read-aloud never speaks with it directly: the
# owner designs once, keeps the sample as a cloned voice (app.voice_clones), and Base speaks every
# answer in that one voice. GPU only: it renders a handful of samples, never read-aloud.
QWEN_DESIGN_MODEL = "qwen3-tts-design"
DESIGN_MAX_DESCRIPTION = 500
# Base clones from 3 to 30 s (app.voice_clones); the PWA's sample line reads in about 12-18 s.
DESIGN_MAX_TEXT = 600
# A clone keeps at most 30 s. Gufo's greedy decode can fail to stop, and llama-swap serves one
# model at a time, so a sample past this is cut off here (closing the request stops the render)
# rather than holding read-aloud behind it.
DESIGN_MAX_PCM = 30 * 2 * 24000


def parse_design_request(raw: bytes) -> tuple[str, str] | None:
    """The /tts/design body's (description, text), bounded, or None when it is not valid."""
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    desc, text = body.get("description"), body.get("text")
    if not (isinstance(desc, str) and isinstance(text, str)):
        return None
    desc, text = desc.strip(), text.strip()
    if not desc or not text or len(desc) > DESIGN_MAX_DESCRIPTION or len(text) > DESIGN_MAX_TEXT:
        return None
    return desc, text


def design_wav(description: str, text: str) -> bytes | None:
    """`text` in a voice VoiceDesign makes from `description`, as a 24 kHz mono PCM16 WAV with no
    padding (what a clone is saved from), or None, logged, when it fails. No Kokoro fallback: a
    sample in some other voice would be saved as the design."""
    _render_timing.phases = {}
    if not QWEN_TTS_URL:
        return None
    started = time.monotonic()
    request = {
        "model": QWEN_DESIGN_MODEL, "input": _normalize_text(_speakable_text(text)),
        "instructions": description, "language": "english", "response_format": "pcm",
    }
    req = urllib.request.Request(
        f"{QWEN_TTS_URL}/upstream/{QWEN_DESIGN_MODEL}/v1/audio/speech",
        data=json.dumps(request).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=QWEN_TIMEOUT_S) as resp:
            pcm = resp.read(DESIGN_MAX_PCM + 1)
        if len(pcm) > DESIGN_MAX_PCM or len(pcm) < 2:
            raise ValueError("no usable audio")
    except Exception as exc:  # noqa: BLE001 — the class and status only, as _qwen_wav logs
        status = f" HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else ""
        print(f"[tts] design failed: {type(exc).__name__}{status}", file=sys.stderr)
        return None
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(QWEN_PCM_RATE)
        w.writeframes(pcm[: len(pcm) - len(pcm) % 2])
    _phases()["qwen_ms"] = _ms_since(started)
    _phases()["audio_s"] = round(len(pcm) / 2 / QWEN_PCM_RATE, 2)
    return out.getvalue()


# --- CED-tiny: the box's sound tagger (Apache-2.0) ------------------------------------------
# No model on the box could hear a sound: the brain takes text and images only, and Parakeet
# writes words. CED-tiny (mispeech/ced-tiny, 6.7 MB of ONNX) scores a clip against AudioSet's 527
# everyday sounds in ~20 ms on two CPU threads, and it scores them all at once, so one clip can be
# both "Speech" and "Dog". The weights are baked into the image (Dockerfile.tts-stt, pinned by
# revision and SHA-256); a box without them answers /tag with 503 and names nothing.
CED_DIR = Path(os.environ.get("BRAIN_CED_DIR", "/opt/ced"))
CED_MODEL = "model.onnx"
CED_LABELS = "config.json"
CED_RATE = 16000
# Its exported graph refuses a clip much over 10 s (a fixed position table) or under ~0.15 s, so a
# long clip is tagged in 10 s windows and each sound keeps its best window's score.
CED_WINDOW = 10 * CED_RATE
CED_MIN = CED_RATE // 4
TAG_MAX_S = 60
TAG_MAX_BYTES = 4 * 1024 * 1024
TAG_TOP = 12
TAG_FLOOR = 0.05

# 0 or 1 (session, labels), or None once a load has failed, so a missing model is not retried on
# every clip.
_tagger_holder: list[Any] = []
_tagger_load_lock = threading.Lock()


def _tagger_available() -> bool:
    return (CED_DIR / CED_MODEL).exists() and (CED_DIR / CED_LABELS).exists()


def _load_tagger() -> Any:
    if not _tagger_holder:
        with _tagger_load_lock:
            if not _tagger_holder:
                loaded: Any = None
                if _tagger_available():
                    try:
                        import onnxruntime as ort

                        opts = ort.SessionOptions()
                        # Two threads: it shares the container's CPU with Kokoro and Parakeet.
                        opts.intra_op_num_threads = 2
                        session = ort.InferenceSession(
                            str(CED_DIR / CED_MODEL), opts, providers=["CPUExecutionProvider"]
                        )
                        id2label = json.loads((CED_DIR / CED_LABELS).read_text())["id2label"]
                        labels = [str(id2label[str(i)]) for i in range(len(id2label))]
                        loaded = (session, labels)
                    except Exception as exc:  # noqa: BLE001 — a bad model must not take TTS down
                        print(f"[tag] sound tagger failed to load: {exc}", file=sys.stderr)
                _tagger_holder.append(loaded)
    return _tagger_holder[0]


def _wav_samples(raw: bytes) -> list[float] | None:
    """A 16-bit PCM WAV as mono floats at 16 kHz, or None for anything else. The page's clips are
    already mono 16 kHz, so the linear resample only runs for a stray clip."""
    try:
        with wave.open(io.BytesIO(raw)) as w:
            if w.getsampwidth() != 2 or w.getnchannels() < 1:
                return None
            channels, rate = w.getnchannels(), w.getframerate()
            pcm = w.readframes(min(w.getnframes(), TAG_MAX_S * rate))
    except (wave.Error, EOFError, ValueError, RuntimeError):
        # RuntimeError: a hostile chunk size trips the stdlib chunk reader itself.
        return None
    if rate <= 0:
        return None
    ints = array("h")
    ints.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if sys.byteorder == "big":
        ints.byteswap()
    if channels > 1:
        n = len(ints) // channels
        mono = [sum(ints[i * channels : (i + 1) * channels]) / channels for i in range(n)]
    else:
        mono = list(ints)
    floats = [x / 32768.0 for x in mono]
    if rate == CED_RATE or not floats:
        return floats
    n = int(len(floats) * CED_RATE / rate)
    step = rate / CED_RATE
    last = len(floats) - 1
    out = []
    for i in range(n):
        pos = i * step
        j = int(pos)
        k = min(j + 1, last)
        frac = pos - j
        out.append(floats[j] * (1 - frac) + floats[k] * frac)
    return out


def _ced_run(session: Any, window: list[float]) -> list[float]:
    import numpy as np

    out = session.run(None, {session.get_inputs()[0].name: np.asarray([window], "float32")})
    return [float(x) for x in out[0][0]]


_tag_lock = threading.Lock()


def tag_wav(raw: bytes) -> list[tuple[str, float]] | None:
    """The clip's likeliest sounds, best first, as (AudioSet label, 0-1 score). None when the
    tagger is not baked or the clip is not a WAV it can read."""
    tagger = _load_tagger()
    if tagger is None:
        return None
    samples = _wav_samples(raw)
    if not samples:
        return None
    session, labels = tagger
    best = [0.0] * len(labels)
    started = time.monotonic()
    with _tag_lock:
        for at in range(0, len(samples), CED_WINDOW):
            window = samples[at : at + CED_WINDOW]
            if len(window) < CED_MIN:
                if at:
                    break
                window = window + [0.0] * (CED_MIN - len(window))
            for i, score in enumerate(_ced_run(session, window)):
                if score > best[i]:
                    best[i] = score
    ranked = sorted(
        ((labels[i], round(s, 3)) for i, s in enumerate(best) if s >= TAG_FLOOR),
        key=lambda pair: -pair[1],
    )[:TAG_TOP]
    if _tts_debug[0]:
        took = round((time.monotonic() - started) * 1000)
        print(f"[tag] {len(samples) / CED_RATE:.1f}s in {took} ms: {ranked[:3]}", file=sys.stderr)
    return ranked


# The tagger's three speaker labels, and the words for each (as the growbot server says them).
VOICE_KINDS = (("Male speech", "a man"), ("Female speech", "a woman"), ("Child speech", "a child"))


def _voice_kind(samples: list[float], spans: list[dict[str, Any]]) -> str:
    """The likeliest of the tagger's speaker labels over one voice's own stretches (up to one
    tagger window of them), or "" when it can't say. On single clips it named a man 89% of
    the time, a woman about 70% and a child only half (children and women are its mix-up)."""
    tagger = _load_tagger()
    if tagger is None or not spans:
        return ""
    session, labels = tagger
    audio: list[float] = []
    for t in spans:
        audio += samples[int(t["start"] * CED_RATE) : int(t["end"] * CED_RATE)]
        if len(audio) >= CED_WINDOW:
            break
    audio = audio[:CED_WINDOW]
    if len(audio) < CED_MIN:
        return ""
    index = {name: i for i, name in enumerate(labels)}
    try:
        with _tag_lock:
            scores = _ced_run(session, audio)
    except Exception:  # noqa: BLE001 — no guess is a fine answer
        return ""
    best = max(VOICE_KINDS, key=lambda pair: scores[index[pair[0]]] if pair[0] in index else 0.0)
    return best[1] if best[0] in index and scores[index[best[0]]] > 0.0 else ""


# Rhubarb Lip Sync (MIT, v1.14), baked at /opt/rhubarb by Dockerfile.tts-stt: a narration line's
# WAV and its words in, a talking puppet's mouth cues out (docs/plans/PUPPETS_PLAN.md §1). It
# measured about 0.6 s of CPU per second of speech, so it runs once per line at narration time,
# one clip at a time on two threads, and Kokoro keeps the rest of the cores. A box without it
# answers /mouth with 503 and the puppet's mouth babbles in time with the line.
RHUBARB = Path(os.environ.get("BRAIN_RHUBARB", "/opt/rhubarb/rhubarb"))
RHUBARB_THREADS = 2
# A line's reads (the word read, and the phonetic one when that held) share one budget, which
# with the wait for the line before stays inside the client's 120 s (narration._MOUTH_TIMEOUT_S),
# so nothing is read for a caller that already gave up. A retry needs a few seconds to be worth it.
RHUBARB_TIMEOUT_S = 100
RHUBARB_LOCK_WAIT_S = 10
RHUBARB_RETRY_MIN_S = 5
MOUTH_MAX_BYTES = 16 * 1024 * 1024
MOUTH_TEXT_CHARS = 2000
MOUTH_SHAPES = frozenset("ABCDEFGHX")
# Rhubarb sometimes lays a vowel over a pause, which opened a puppet's mouth on silence (owner
# review, 2026-12-30). A 20 ms window under this RMS is quiet: Kokoro's pauses measure under
# 0.006 and its quietest speech over 0.02. A cloned voice speaks about 6 dB quieter, and there
# the same line rested the mouth on whole words ("The Keeper's Light", 2027-01-01: "the mouth
# movement often doesn't match the vocals"), so the line's own loud level lowers it to an
# eighth of that level, never under the floor. A cue quiet all through rests; one that runs
# from a word into a pause (or out of one) rests only for the quiet part.
MOUTH_QUIET_RMS = 0.01
MOUTH_QUIET_FLOOR = 0.003
MOUTH_QUIET_SHARE = 1 / 8
MOUTH_QUIET_WINDOW = CED_RATE // 50
MOUTH_HOP = CED_RATE // 100
MOUTH_TRIM_S = 0.06
# A quiet run inside a cue rests only when it is this long between loud windows (a silence of
# about 0.17 s, since the edge windows reach into it): shorter ones are a stop's closure inside
# a word, which the driver would merge away anyway.
MOUTH_PAUSE_S = 0.15
# Rhubarb's word recognizer reads a cloned voice poorly: on that video it held B, its near-shut
# consonant, through 47% of the loud voiced moments (the vowel at each syllable's peak), the
# 0.8 s of "clock struck" among them, so the mouth looked shut while the voice was loudest. A
# syllable's peak (a window within 12 dB of the line's loud level, voiced by its zero crossings,
# the loudest within 70 ms) that lands on a rest or on a B held MOUTH_OPEN_B_S or longer opens
# to C for MOUTH_OPEN_S around it. A short B is a consonant or an "ee" and stays, and so do A and
# G, the closures and f/v a face must show.
MOUTH_PEAK_SHARE = 0.25
MOUTH_VOICED_ZCR = 0.12
MOUTH_PEAK_SPAN_S = 0.07
MOUTH_PEAK_GAP_S = 0.09
MOUTH_OPEN_B_S = 0.2
MOUTH_OPEN_S = 0.12
# Two syllables under one open shape read as one ("still like some syllables could be more
# distinct", owner, 2027-01-01): 28% of neighboring syllables on that video showed one mouth
# from peak to peak. Where the voice dips between two peaks under MOUTH_PART_DIP of the
# softer one and a single open shape spans the dip, a near-shut B parts them for
# MOUTH_PART_S, three frames, the shortest B the driver keeps inside open speech. Rhubarb often
# put a B there already, but one or two frames long, and the driver merged it away as a blip:
# such a B at a dip grows to MOUTH_PART_S.
MOUTH_PART_GAP_S = 0.45
MOUTH_PART_DIP = 0.6
MOUTH_PART_S = 0.11
# What an open shape keeps either side of a parting B: two frames, the driver's shortest hold.
MOUTH_PART_KEEP_S = 0.07
MOUTH_PART_NEAR_S = 0.06
MOUTH_PART_MARGIN_S = 0.03
# Every syllable opened about the same, where animators open the stressed one widest and the
# rest less (research, 2027-01-01: Williams' accents, JALI's loudness-sized jaw). In each phrase
# (peaks no more than MOUTH_PHRASE_GAP_S apart) the loudest quarter of the syllables open a
# size up (eh to ah, oo to oh) and the quietest MOUTH_QUIET_PEAKS a size down (ah to eh, oh to
# oo). A wide mouth needs MOUTH_WIDE_S to show: the driver turns a shorter D back into C.
MOUTH_PHRASE_GAP_S = 0.5
MOUTH_LOUD_PEAKS = 0.25
MOUTH_QUIET_PEAKS = 0.4
MOUTH_WIDE_S = 0.1
MOUTH_UP = {"C": "D", "H": "D", "F": "E"}
MOUTH_DOWN = {"D": "C", "E": "F"}
# m/b/p and f/v held three frames, the 80-100 ms animators and Rhubarb give a closure to read,
# the time taken from the sound before as Williams does, else from a rest after; each
# neighbor keeps MOUTH_PART_KEEP_S.
MOUTH_CLOSE_S = 0.1
MOUTH_OPEN_SHAPES = frozenset("CDEFH")
# What a read that never moved looks like (`_held`).
MOUTH_HELD_S = 1.0
MOUTH_MIN_SPEECH_S = 0.8
MOUTH_MIN_RATE = 2
_rhubarb_lock = threading.Lock()


def rhubarb_available() -> bool:
    return RHUBARB.is_file() and os.access(RHUBARB, os.X_OK)


# The speech-sound aligner (sadda-speech/wav2vec2-espeak-ctc, Apache-2.0: Meta's
# wav2vec2-lv-60-espeak-cv-ft as ONNX), baked at /opt/aligner by Dockerfile.tts-stt and upcast
# there to fp32, which ran five times faster on CPU than the published fp16 with the same
# alignments. Rhubarb guesses a line's sounds from the audio and got them wrong on the owner's
# cloned voice; this model hears espeak-ng's phonemes of the words the line was written with and
# places each in the audio at 20 ms, so a puppet's mouth follows what was said, in the order it
# was said, for any voice (research, 2027-01-01: forced alignment is the accurate way to time a
# mouth). A box without it reads lines with Rhubarb as before.
ALIGNER_DIR = Path(os.environ.get("BRAIN_ALIGNER_DIR", "/opt/aligner"))
ALIGNER_MODEL = "model.onnx"
ALIGNER_VOCAB = "vocab.json"
ALIGNER_FRAME_S = 0.02
ALIGNER_BLANK = 0
# About 1.3 GB resident while loaded, so it is let go after a quiet spell rather than kept
# beside Kokoro's sessions for good. A video's narration reads its lines back to back.
ALIGNER_IDLE_S = 300
ALIGNER_LOCK_WAIT_S = 10
# It reads about three times faster than real time on its two threads, so a line over this
# goes to Rhubarb: the read, a cold load and the wait all stay well inside the client's 120 s.
ALIGNER_MAX_S = 30
ALIGNER_ESPEAK_TIMEOUT_S = 10
# The model marks a phone where it is surest, about its middle: vowels came out 10 ms before
# their loudness peak where Rhubarb's open shapes start 40 ms before. Each phone starts this
# much earlier, which scored best on "The Keeper's Light" of 0-60 ms.
ALIGNER_LEAD_S = 0.03
# A phone whose next one starts this long after it sits before a pause: it holds ALIGNER_HOLD_S
# and the mouth rests until the next.
ALIGNER_REST_S = 0.3
ALIGNER_HOLD_S = 0.2
# What each espeak phone shows, as Rhubarb's shapes. The painted "ee" barely differs from rest
# on the owner's puppets, so a short i/ɪ shows eh, and only the long "ee" keeps B; h takes the
# shape of the vowel it breathes into. Anything not listed (most consonants) is B.
ALIGNER_SHAPES = {
    **dict.fromkeys(("m", "b", "p"), "A"),
    **dict.fromkeys(("f", "v"), "G"),
    **dict.fromkeys(("l", "ɫ", "əl"), "H"),
    **dict.fromkeys(("w", "u", "uː", "ʊ", "ʊɹ", "ju"), "F"),
    **dict.fromkeys(("oʊ", "o", "oː", "ɔ", "ɔː", "ɔːɹ", "ɚ", "ɜː", "ɔɪ", "oːɹ"), "E"),
    **dict.fromkeys(("ɑ", "ɑː", "ɑːɹ", "a", "aɪ", "aʊ", "aɪɚ", "aɪə"), "D"),
    **dict.fromkeys(("ɛ", "e", "eɪ", "æ", "ʌ", "ə", "ɐ", "ɛɹ", "i", "ɪ", "ɪɹ", "iə"), "C"),
    **dict.fromkeys(("iː", "j"), "B"),
}
# 0 or 1 (session, vocab), or None once a load failed, so a broken model is not retried.
_aligner_holder: list[Any] = []
_aligner_load_lock = threading.Lock()
_aligner_lock = threading.Lock()
_aligner_release: list[threading.Timer] = []
_aligner_used = [0.0]


def aligner_available() -> bool:
    """Baked, and not failed to load (a failure holds until the service restarts)."""
    files = (ALIGNER_MODEL, ALIGNER_MODEL + ".data", ALIGNER_VOCAB)
    return _aligner_holder != [None] and all((ALIGNER_DIR / f).is_file() for f in files)


def _load_aligner() -> Any:
    with _aligner_load_lock:
        if not _aligner_holder:
            loaded: Any = None
            try:
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = RHUBARB_THREADS
                session = ort.InferenceSession(
                    str(ALIGNER_DIR / ALIGNER_MODEL), opts, providers=["CPUExecutionProvider"]
                )
                vocab = json.loads((ALIGNER_DIR / ALIGNER_VOCAB).read_text(encoding="utf-8"))
                loaded = (session, {str(k): int(v) for k, v in vocab.items()})
            except Exception as exc:  # noqa: BLE001 — a bad model must not take TTS down
                print(f"[mouth] aligner failed to load: {exc}", file=sys.stderr)
            _aligner_holder.append(loaded)
        _aligner_used[0] = time.monotonic()
        for timer in _aligner_release:
            timer.cancel()
        _aligner_release.clear()
        if _aligner_holder[0] is not None:
            timer = threading.Timer(ALIGNER_IDLE_S, _drop_aligner)
            timer.daemon = True
            timer.start()
            _aligner_release.append(timer)
        return _aligner_holder[0]


def _drop_aligner() -> None:
    # A read under way holds _aligner_lock; the session goes once it is done.
    with _aligner_lock, _aligner_load_lock:
        idle = time.monotonic() - _aligner_used[0] >= ALIGNER_IDLE_S - 1
        if idle and _aligner_holder and _aligner_holder[0] is not None:
            _aligner_holder.clear()


def _espeak_phones(text: str, vocab: dict[str, int]) -> list[str] | None:
    """espeak-ng's American phonemes for `text`, as tokens of the model's vocabulary (stress
    marks dropped, a phone it does not know skipped), or None when espeak fails."""
    try:
        done = subprocess.run(
            ["espeak-ng", "-q", "--ipa", "--sep= ", "-v", "en-us"],
            input=text,
            capture_output=True,
            text=True,
            timeout=ALIGNER_ESPEAK_TIMEOUT_S,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    phones = [p.replace("ˈ", "").replace("ˌ", "") for p in done.stdout.split()]
    return [p for p in phones if p in vocab]


def _aligner_run(session: Any, samples: list[float], ids: list[int]) -> list[list[float]]:
    """Each 20 ms frame's log-probability of the blank and of each of `ids`, in that order."""
    import numpy as np

    x = np.asarray(samples, "float32")
    x = (x - x.mean()) / (x.std() + 1e-7)
    logits = session.run(None, {session.get_inputs()[0].name: x[None]})[0][0].astype("float32")
    logp = logits - logits.max(axis=1, keepdims=True)
    logp = logp - np.log(np.exp(logp).sum(axis=1, keepdims=True))
    return logp[:, [ALIGNER_BLANK, *ids]].tolist()


def _ctc_align(logp: list[list[float]], ids: list[int]) -> list[tuple[int, int]] | None:
    """The likeliest path of the phones `ids` through CTC frames (`logp[t][0]` the blank,
    `logp[t][1 + j]` phone j), as each phone's (first, last + 1) frame, or None when the
    frames cannot hold them."""
    frames, n = len(logp), len(ids)
    states = 2 * n + 1  # blank, phone 0, blank, phone 1, ..., blank
    if n == 0 or frames < n:
        return None
    neg = float("-inf")

    def emit(t: int, s: int) -> float:
        return logp[t][0] if s % 2 == 0 else logp[t][1 + s // 2]

    score = [neg] * states
    score[0], score[1] = emit(0, 0), emit(0, 1)
    back: list[list[int]] = [[0] * states]
    for t in range(1, frames):
        row, steps = [neg] * states, [0] * states
        for s in range(states):
            best, step = score[s], 0
            if s >= 1 and score[s - 1] > best:
                best, step = score[s - 1], 1
            # A phone may follow the phone before without a blank between, unless it is the
            # same phone, which CTC could not then tell from one held.
            if s % 2 == 1 and s >= 3 and score[s - 2] > best and ids[s // 2] != ids[s // 2 - 1]:
                best, step = score[s - 2], 2
            if best > neg:
                row[s], steps[s] = best + emit(t, s), step
        score = row
        back.append(steps)
    s = states - 1 if score[states - 1] >= score[states - 2] else states - 2
    if score[s] == neg:
        return None
    path = [0] * frames
    for t in range(frames - 1, -1, -1):
        path[t] = s
        s -= back[t][s]
    spans: list[list[int]] = []
    for t, s in enumerate(path):
        if s % 2 == 1:
            if spans and spans[-1][0] == s // 2:
                spans[-1][2] = t + 1
            else:
                spans.append([s // 2, t, t + 1])
    if len(spans) != n:
        return None
    return [(first, last) for _, first, last in spans]


def _phone_cues(
    phones: list[str], spans: list[tuple[int, int]], duration: float
) -> list[dict[str, Any]]:
    """Mouth cues from aligned phones: each phone's shape from its start to the next one's, a
    long gap resting after ALIGNER_HOLD_S, and rest before the first and after the last."""
    starts = [max(0.0, first * ALIGNER_FRAME_S - ALIGNER_LEAD_S) for first, _ in spans]
    out: list[dict[str, Any]] = []

    def put(start: float, end: float, value: str) -> None:
        start, end = round(start, 3), round(min(end, duration), 3)
        if end <= start:
            return
        if out and out[-1]["value"] == value:
            out[-1]["end"] = end
        else:
            out.append({"start": start, "end": end, "value": value})

    put(0.0, starts[0] if starts else duration, "X")
    for k, phone in enumerate(phones):
        start = starts[k]
        last = k == len(phones) - 1
        nxt = duration if last else starts[k + 1]
        value = ALIGNER_SHAPES.get(phone, "B")
        if phone == "h" and not last:
            value = ALIGNER_SHAPES.get(phones[k + 1], "B")
        hold = start + ALIGNER_HOLD_S
        if nxt - start > ALIGNER_REST_S or last:
            put(start, min(nxt, hold), value)
            put(hold, nxt, "X")
        else:
            put(start, nxt, value)
    return out


def _aligned_cues(wav: bytes, text: str) -> list[dict[str, Any]] | None:
    """Mouth cues for a line from its phones placed by the aligner, or None when the aligner
    is missing, busy, or cannot place the words, and the line goes to Rhubarb instead."""
    if not text.strip() or not aligner_available():
        return None
    samples = _wav_samples(wav)
    if not samples or len(samples) > ALIGNER_MAX_S * CED_RATE:
        return None
    duration = len(samples) / CED_RATE
    if not _aligner_lock.acquire(timeout=ALIGNER_LOCK_WAIT_S):
        print("[mouth] aligner busy; reading with Rhubarb", file=sys.stderr)
        return None
    try:
        model = _load_aligner()
        if model is None:
            return None
        session, vocab = model
        phones = _espeak_phones(_speakable_text(text[:MOUTH_TEXT_CHARS]), vocab)
        if not phones:
            return None
        ids = [vocab[p] for p in phones]
        spans = _ctc_align(_aligner_run(session, samples, ids), ids)
    finally:
        _aligner_lock.release()
    if spans is None:
        return None
    return _phone_cues(phones, spans, duration)


def mouth_cues(wav: bytes, text: str) -> list[dict[str, Any]] | None:
    """`[{"start", "end", "value"}]` for a WAV, `value` one of A-H or X (rest), or None when
    no read works. A line with words is timed by the aligner where it is baked
    (`_aligned_cues`), else read by Rhubarb, whose recognizer the words steer. A Rhubarb read
    that came back as one shape held over the line is read again with Rhubarb's
    phonetic recognizer, and None when that is no better, so the puppet babbles in time: on
    one of the owner's cloned voices the word recognizer held a "B" for all 1.5 s of
    "Hello how are you today", and the mouth never opened (owner, 2026-12-31: "Just the custom
    voice made in the puppet screen doesn't work")."""
    began = time.monotonic()
    try:
        aligned = _aligned_cues(wav, text)
    except Exception as exc:  # noqa: BLE001 — Rhubarb still reads the line
        print(f"[mouth] aligner failed: {exc}", file=sys.stderr)
        aligned = None
    if aligned is not None:
        levels = _levels(wav)
        return _shape_line(_rest_on_silence(aligned, levels), levels)
    if not rhubarb_available():
        return None
    # A caller that gave up has no way to cancel its read, so a backlog is refused here
    # rather than read for nobody, and both reads of a line share one budget under one hold.
    if not _rhubarb_lock.acquire(timeout=RHUBARB_LOCK_WAIT_S):
        print("[mouth] lip sync busy; refused", file=sys.stderr)
        return None
    try:
        # The aligner's try counts against the same budget, so a line it gave up on still
        # answers inside the client's timeout.
        deadline = began + RHUBARB_TIMEOUT_S
        with tempfile.TemporaryDirectory(prefix="mouth-") as work:
            clip, words = Path(work) / "line.wav", Path(work) / "line.txt"
            clip.write_bytes(wav)
            if text.strip():
                words.write_text(text[:MOUTH_TEXT_CHARS], encoding="utf-8")
            levels = _levels(wav)
            cues = _rhubarb(clip, words if text.strip() else None, deadline)
            if cues is None:
                return None
            if not _held(cues := _rest_on_silence(cues, levels)):
                return _shape_line(_open_syllables(cues, levels), levels)
            if deadline - time.monotonic() < RHUBARB_RETRY_MIN_S:
                return None
            print("[mouth] one shape held over the line; read phonetically", file=sys.stderr)
            again = _rhubarb(clip, None, deadline, phonetic=True)
            if again is None or _held(again := _rest_on_silence(again, levels)):
                return None
            return _shape_line(_open_syllables(again, levels), levels)
    finally:
        _rhubarb_lock.release()


def _rhubarb(
    clip: Path, words: Path | None, deadline: float, *, phonetic: bool = False
) -> list[dict[str, Any]] | None:
    cmd = [str(RHUBARB), "-q", "-f", "json", "--extendedShapes", "GHX"]
    cmd += ["--threads", str(RHUBARB_THREADS)]
    if phonetic:
        cmd += ["-r", "phonetic"]
    if words is not None:
        cmd += ["-d", str(words)]
    cmd.append(str(clip))
    try:
        done = subprocess.run(  # noqa: S603 - a fixed binary and our own temp files
            cmd,
            capture_output=True,
            timeout=max(1.0, deadline - time.monotonic()),
            check=False,
        )
    except subprocess.TimeoutExpired:
        print("[mouth] rhubarb ran out of time", file=sys.stderr)
        return None
    if done.returncode != 0:
        print(f"[mouth] rhubarb exited {done.returncode}: {done.stderr[-300:]!r}", file=sys.stderr)
        return None
    raw = json.loads(done.stdout).get("mouthCues")
    if not isinstance(raw, list):
        return None
    cues = []
    for cue in raw:
        value = str(cue.get("value", ""))
        if value not in MOUTH_SHAPES:
            continue
        start, end = round(float(cue["start"]), 3), round(float(cue["end"]), 3)
        cues.append({"start": start, "end": end, "value": value})
    return cues


def _held(cues: list[dict[str, Any]]) -> bool:
    """Whether a read is one shape held where speech should change it: a shape over a second
    long, or a line of speech with fewer than MOUTH_MIN_RATE shapes a second. Rhubarb read the
    box's Kokoro and Qwen3 voices at five to seven a second, its longest shape half a second."""
    said = [c for c in cues if c["value"] != "X"]
    if any(c["end"] - c["start"] > MOUTH_HELD_S for c in said):
        return True
    seconds = sum(c["end"] - c["start"] for c in said)
    return seconds >= MOUTH_MIN_SPEECH_S and len(said) < seconds * MOUTH_MIN_RATE


Levels = list[tuple[float, float]]


def _levels(wav: bytes) -> Levels:
    """Each MOUTH_HOP of a WAV as the RMS and zero-crossing rate of the MOUTH_QUIET_WINDOW from
    there; empty for a clip that won't read."""
    samples = _wav_samples(wav) or []
    out: Levels = []
    for at in range(0, max(0, len(samples) - MOUTH_QUIET_WINDOW + 1), MOUTH_HOP):
        part = samples[at : at + MOUTH_QUIET_WINDOW]
        rms = (sum(v * v for v in part) / len(part)) ** 0.5
        crossings = sum(1 for a, b in zip(part, part[1:]) if (a < 0) != (b < 0))
        out.append((rms, crossings / len(part)))
    return out


def _loud_level(levels: Levels) -> float:
    ranked = sorted(rms for rms, _ in levels)
    return ranked[int(len(ranked) * 0.9)] if ranked else 0.0


def _quiet_bar(levels: Levels) -> float:
    return min(MOUTH_QUIET_RMS, max(MOUTH_QUIET_FLOOR, _loud_level(levels) * MOUTH_QUIET_SHARE))


def _said_spans(start: float, end: float, loud: list[int]) -> list[tuple[float, float]]:
    """Where a cue from `start` to `end` is spoken, from its loud windows: a quiet run of
    MOUTH_TRIM_S at either end, or MOUTH_PAUSE_S inside, is left out."""
    hop, window = MOUTH_HOP / CED_RATE, MOUTH_QUIET_WINDOW / CED_RATE
    spans = [[loud[0] * hop, loud[0] * hop + window]]
    for k in loud[1:]:
        if k * hop - spans[-1][1] >= MOUTH_PAUSE_S:
            spans.append([k * hop, k * hop + window])
        else:
            spans[-1][1] = k * hop + window
    if spans[0][0] - start < MOUTH_TRIM_S:
        spans[0][0] = start
    if end - spans[-1][1] < MOUTH_TRIM_S:
        spans[-1][1] = end
    return [(round(max(start, a), 3), round(min(end, b), 3)) for a, b in spans]


def _rest_on_silence(cues: list[dict[str, Any]], levels: Levels) -> list[dict[str, Any]]:
    """`cues` with the quiet in each turned to a rest: a cue quiet all through rests, and a
    quiet run of MOUTH_TRIM_S or more at its start or end, or MOUTH_PAUSE_S inside it (a
    vowel Rhubarb held from one word over a pause into the next), is split off as a rest. A
    cue past the readable audio, or a clip that won't read, keeps what Rhubarb said."""
    if not levels:
        return cues
    quiet = _quiet_bar(levels)
    hop, window = MOUTH_HOP / CED_RATE, MOUTH_QUIET_WINDOW / CED_RATE
    last = len(levels) - 1
    out: list[dict[str, Any]] = []
    for cue in cues:
        start, end = cue["start"], cue["end"]
        lo, hi = round(start / hop), round((end - window) / hop)
        if cue["value"] in "AX" or end - start <= 0 or end > len(levels) * hop + window:
            out.append(cue)
            continue
        loud = [k for k in range(lo, max(lo + 1, hi + 1)) if levels[min(k, last)][0] >= quiet]
        if not loud:
            out.append({**cue, "value": "X"})
            continue
        at = start
        for a, b in _said_spans(start, end, loud):
            if a > at:
                out.append({"start": at, "end": a, "value": "X"})
            out.append({**cue, "start": a, "end": b})
            at = b
        if at < end:
            out.append({"start": at, "end": end, "value": "X"})
    return out


def _peak_windows(levels: Levels) -> list[int]:
    """Each voiced syllable's loudest window. Never under the quiet bar, so a line that is
    mostly pause can't count its room tone."""
    floor = max(_loud_level(levels) * MOUTH_PEAK_SHARE, _quiet_bar(levels))
    span = round(MOUTH_PEAK_SPAN_S * CED_RATE / MOUTH_HOP)
    gap = round(MOUTH_PEAK_GAP_S * CED_RATE / MOUTH_HOP)
    peaks: list[int] = []
    for k, (rms, zcr) in enumerate(levels):
        if rms < floor or zcr > MOUTH_VOICED_ZCR:
            continue
        if rms < max(r for r, _ in levels[max(0, k - span) : k + span + 1]):
            continue
        if peaks and k - peaks[-1] < gap:
            if rms > levels[peaks[-1]][0]:
                peaks[-1] = k
            continue
        peaks.append(k)
    return peaks


def _window_s(k: int) -> float:
    return (k * MOUTH_HOP + MOUTH_QUIET_WINDOW / 2) / CED_RATE


def _syllable_peaks(levels: Levels) -> list[float]:
    """The middle of each voiced syllable's loudest window, in seconds."""
    return [_window_s(k) for k in _peak_windows(levels)]


def _open_syllables(cues: list[dict[str, Any]], levels: Levels) -> list[dict[str, Any]]:
    """`cues` with a C over each syllable's peak that fell on a rest or a long-held B. Whether
    a B is held is read from Rhubarb's cue, before any peak split it."""
    peaks = _syllable_peaks(levels) if levels else []
    half = MOUTH_OPEN_S / 2
    out: list[dict[str, Any]] = []
    for cue in cues:
        start, end = cue["start"], cue["end"]
        held_b = cue["value"] == "B" and end - start >= MOUTH_OPEN_B_S
        opens: list[list[float]] = []
        if cue["value"] == "X" or held_b:
            for peak in (p for p in peaks if start <= p < end):
                lo, hi = max(start, peak - half), min(end, peak + half)
                if opens and lo <= opens[-1][1] + 0.02:
                    opens[-1][1] = hi
                else:
                    opens.append([lo, hi])
        at = start
        for lo, hi in opens:
            # A sliver left either side would only flicker, so the C takes it.
            lo = at if lo - at < 0.02 else round(lo, 3)
            hi = end if end - hi < 0.02 else round(hi, 3)
            if lo > at:
                out.append({**cue, "start": at, "end": lo})
            out.append({"start": lo, "end": hi, "value": "C"})
            at = hi
        if at < end or not opens:
            out.append({**cue, "start": at} if opens else dict(cue))
    return out


def _keep(cue: dict[str, Any]) -> float:
    # An accent's D shorter than its width falls back to C in the driver and never shows.
    return MOUTH_WIDE_S if cue["value"] == "D" else MOUTH_PART_KEEP_S


def _grow_parting(out: list[dict[str, Any]], at: int, lo: float, hi: float) -> bool:
    """Grow the short B at `out[at]`, between two open shapes, to MOUTH_PART_S from their
    spare, as far as each keeps MOUTH_PART_KEEP_S and the B stays inside `lo`..`hi`. Whether
    the B is a parting now."""
    if at == 0 or at == len(out) - 1:
        return False
    prev, cue, nxt = out[at - 1], out[at], out[at + 1]
    need = MOUTH_PART_S - (cue["end"] - cue["start"])
    if need <= 0:
        return True
    if prev["value"] not in MOUTH_OPEN_SHAPES or nxt["value"] not in MOUTH_OPEN_SHAPES:
        return False
    room_before = max(0.0, min(prev["end"] - prev["start"] - _keep(prev), cue["start"] - lo))
    room_after = max(0.0, min(nxt["end"] - nxt["start"] - _keep(nxt), hi - cue["end"]))
    if room_before + room_after < need - 1e-6:
        return False
    before = min(need / 2, room_before)
    after = min(need - before, room_after)
    before = need - after
    cue["start"] = prev["end"] = round(cue["start"] - before, 3)
    cue["end"] = nxt["start"] = round(cue["end"] + after, 3)
    return True


def _shape_line(cues: list[dict[str, Any]], levels: Levels) -> list[dict[str, Any]]:
    """The passes after a read's syllables are opened: sizes, partings, then closures."""
    return _hold_closures(_part_syllables(_size_syllables(cues, levels), levels), levels)


def _size_syllables(cues: list[dict[str, Any]], levels: Levels) -> list[dict[str, Any]]:
    """`cues` with each phrase's loudest syllables a mouth size up and its quietest one down."""
    peaks = _peak_windows(levels) if levels else []
    gap = MOUTH_PHRASE_GAP_S * CED_RATE / MOUTH_HOP
    phrases: list[list[int]] = []
    for k in peaks:
        if phrases and k - phrases[-1][-1] <= gap:
            phrases[-1].append(k)
        else:
            phrases.append([k])
    size: dict[float, int] = {}
    for phrase in phrases:
        ranked = sorted(phrase, key=lambda k: levels[k][0], reverse=True)
        loud = max(1, round(len(ranked) * MOUTH_LOUD_PEAKS))
        quiet = int(len(ranked) * MOUTH_QUIET_PEAKS) if len(ranked) > 2 else 0
        for k in ranked[:loud]:
            size[_window_s(k)] = 1
        for k in ranked[len(ranked) - quiet :]:
            size.setdefault(_window_s(k), -1)
    out: list[dict[str, Any]] = []
    half = MOUTH_WIDE_S / 2
    for cue in cues:
        start, end = cue["start"], cue["end"]
        marks = {t: v for t, v in size.items() if start <= t < end}
        if set(marks.values()) == {-1}:
            out.append({**cue, "value": MOUTH_DOWN.get(cue["value"], cue["value"])})
            continue
        loud = [t for t, v in marks.items() if v == 1]
        if len(loud) != 1 or cue["value"] not in MOUTH_UP or end - start < MOUTH_WIDE_S:
            out.append(dict(cue))
            continue
        # Only the accent pops wide: the rest of a long cue keeps its size, as a mouth that
        # held ah through a whole word read as shouting.
        mid = min(max(loud[0], start + half), end - half)
        lo, hi = round(mid - half, 3), round(mid + half, 3)
        lo = start if lo - start < 0.02 else lo
        hi = end if end - hi < 0.02 else hi
        if lo > start:
            out.append({**cue, "end": lo})
        out.append({**cue, "start": lo, "end": hi, "value": MOUTH_UP[cue["value"]]})
        if hi < end:
            out.append({**cue, "start": hi})
    return out


def _hold_closures(cues: list[dict[str, Any]], levels: Levels) -> list[dict[str, Any]]:
    """`cues` with each m/b/p (A) and f/v (G) held MOUTH_CLOSE_S where its neighbors spare it.
    It borrows from the sound before, as far as that keeps its hold (an accent's D its full
    width) and stays MOUTH_PART_MARGIN_S clear of its syllable's peak. It borrows forward
    only from a rest: Rhubarb ends a closure on its release, and moving that into a vowel
    would open the vowel late."""
    peaks = [_window_s(k) for k in _peak_windows(levels)] if levels else []
    out = [dict(c) for c in cues]
    for i, cue in enumerate(out):
        if cue["value"] not in "AG":
            continue
        need = MOUTH_CLOSE_S - (cue["end"] - cue["start"])
        if need <= 1e-6:
            continue
        if i > 0:
            prev = out[i - 1]
            said = [t for t in peaks if prev["start"] <= t < prev["end"]]
            floor = max([prev["start"] + _keep(prev)] + [t + MOUTH_PART_MARGIN_S for t in said])
            take = min(need, max(0.0, prev["end"] - floor))
            if take > 1e-6:
                cue["start"] = prev["end"] = round(cue["start"] - take, 3)
                need -= take
        if need > 1e-6 and i < len(out) - 1 and out[i + 1]["value"] == "X":
            nxt = out[i + 1]
            take = min(need, max(0.0, nxt["end"] - nxt["start"] - MOUTH_PART_KEEP_S))
            if take > 1e-6:
                cue["end"] = nxt["start"] = round(cue["end"] + take, 3)
    return out


def _look(value: str) -> str:
    # An accent's D is its C popped wider, so a run of them is still one mouth to part.
    return "C" if value in "HD" else value


def _part_syllables(cues: list[dict[str, Any]], levels: Levels) -> list[dict[str, Any]]:
    """`cues` with a B at the dip between two neighboring syllables that one open shape spans.
    A parting stays MOUTH_PART_MARGIN_S clear of both peaks, so it never shuts a vowel."""
    peaks = _peak_windows(levels) if levels else []
    gap = MOUTH_PART_GAP_S * CED_RATE / MOUTH_HOP
    dips: list[tuple[float, float, float]] = []
    for a, b in zip(peaks, peaks[1:], strict=False):
        if b - a > gap:
            continue
        low = min(range(a + 1, b), key=lambda k: levels[k][0], default=None)
        if low is None or levels[low][0] >= MOUTH_PART_DIP * min(levels[a][0], levels[b][0]):
            continue
        dips.append((_window_s(a), _window_s(low), _window_s(b)))
    out = [dict(c) for c in cues]
    half = MOUTH_PART_S / 2
    for first, dip, second in dips:
        lo_bound, hi_bound = first + MOUTH_PART_MARGIN_S, second - MOUTH_PART_MARGIN_S
        if hi_bound - lo_bound < MOUTH_PART_S:
            continue
        # Rhubarb's own B between the peaks, the one nearest the dip, grows first.
        near = [
            i
            for i, c in enumerate(out)
            if c["value"] == "B"
            and c["start"] >= lo_bound - 1e-6
            and c["end"] <= hi_bound + 1e-6
            and abs((c["start"] + c["end"]) / 2 - dip) <= MOUTH_PART_NEAR_S
        ]
        if near:
            best = min(near, key=lambda i: abs((out[i]["start"] + out[i]["end"]) / 2 - dip))
            if _grow_parting(out, best, lo_bound, hi_bound):
                continue
        mid = min(max(dip, lo_bound + half), hi_bound - half)
        at = next((i for i, c in enumerate(out) if c["start"] <= mid < c["end"]), None)
        if at is None or out[at]["value"] not in MOUTH_OPEN_SHAPES:
            continue
        # Only where the mouth would barely change between the peaks: the run of cues that
        # look alike around the dip (C, H and D are one open mouth) spans both.
        look = _look(out[at]["value"])
        lo_i, hi_i = at, at
        while lo_i > 0 and _look(out[lo_i - 1]["value"]) == look:
            lo_i -= 1
        while hi_i < len(out) - 1 and _look(out[hi_i + 1]["value"]) == look:
            hi_i += 1
        if out[lo_i]["start"] > first or out[hi_i]["end"] <= second:
            continue
        cue = out[at]
        lo, hi = round(mid - half, 3), round(mid + half, 3)
        # Too near the edge of a cue whose run goes on (an accent's D next to it), the B
        # slides to that edge, so the mouth on the far side keeps its whole hold.
        keep = _keep(cue) - 1e-6
        edge_lo, edge_hi = cue["end"] - MOUTH_PART_S, cue["start"] + MOUTH_PART_S
        fits_end = lo_bound - 1e-6 <= edge_lo and cue["end"] <= hi_bound + 1e-6
        fits_start = lo_bound - 1e-6 <= cue["start"] and edge_hi <= hi_bound + 1e-6
        if cue["end"] - hi < keep and at < hi_i and fits_end:
            lo, hi = round(edge_lo, 3), cue["end"]
        elif lo - cue["start"] < keep and at > lo_i and fits_start:
            lo, hi = cue["start"], round(edge_hi, 3)
        # The open shape keeps a hold on both sides, else the B would swallow a syllable's
        # own mouth.
        keep_lo = lo == cue["start"] or lo - cue["start"] >= keep
        keep_hi = hi == cue["end"] or cue["end"] - hi >= keep
        if not (keep_lo and keep_hi):
            continue
        out[at : at + 1] = [
            *([{**cue, "end": lo}] if lo > cue["start"] else []),
            {"start": lo, "end": hi, "value": "B"},
            *([{**cue, "start": hi}] if hi < cue["end"] else []),
        ]
    return out


# BiRefNet-lite (MIT, onnx-community/BiRefNet_lite-ONNX), baked at /opt/birefnet by
# Dockerfile.tts-stt: a painted puppet's face in, how much of each pixel is the character out.
# It replaced cutting the face off a painted green screen, whose color always crept into the rim
# (owner, 2026-12-30: "Were getting green fringe still.... Is the a better way?"). The api
# resizes, so this side takes and gives raw bytes and needs no image library: MATTE_SIDE² RGB in,
# MATTE_SIDE² 0-255 coverage out. About 10 s on four CPU threads, once per puppet. One run peaks
# near 7 GB, so it runs in its own process (matte_run.py) that hands all of it back when it
# exits, rather than leaving the speech server that much larger for good.
BIREFNET = Path(os.environ.get("BRAIN_BIREFNET", "/opt/birefnet/model.onnx"))
MATTE_SCRIPT = Path(__file__).with_name("matte_run.py")
MATTE_SIDE = 1024
MATTE_TIMEOUT_S = 60
MATTE_LOCK_WAIT_S = 50
_matte_lock = threading.Lock()


def matte_available() -> bool:
    return BIREFNET.is_file()


def _matte_run(rgb: bytes) -> bytes | None:
    done = subprocess.run(  # noqa: S603 - our own script and model path
        [sys.executable, str(MATTE_SCRIPT), str(BIREFNET), str(MATTE_SIDE)],
        input=rgb,
        capture_output=True,
        timeout=MATTE_TIMEOUT_S,
        check=False,
    )
    if done.returncode != 0:
        print(f"[matte] cutout exited {done.returncode}: {done.stderr[-300:]!r}", file=sys.stderr)
        return None
    return done.stdout


def matte(rgb: bytes) -> bytes | None:
    """The coverage of a MATTE_SIDE² RGB picture, one byte a pixel, or None when the model is
    not baked, is busy past the wait, or fails."""
    if len(rgb) != MATTE_SIDE * MATTE_SIDE * 3 or not matte_available():
        return None
    # One at a time: two runs at once would need twice the peak.
    if not _matte_lock.acquire(timeout=MATTE_LOCK_WAIT_S):
        print("[matte] cutout busy; refused", file=sys.stderr)
        return None
    try:
        started = time.monotonic()
        out = _matte_run(rgb)
    except Exception as exc:  # noqa: BLE001 — a failed cutout is a 503, never a dead server
        print(f"[matte] cutout failed: {exc}", file=sys.stderr)
        return None
    finally:
        _matte_lock.release()
    if out is None or len(out) != MATTE_SIDE * MATTE_SIDE:
        return None
    print(f"[matte] cut out in {time.monotonic() - started:.1f}s", file=sys.stderr)
    return out


def multipart_file(content_type: str, body: bytes) -> bytes | None:
    """The `file` part of a multipart/form-data body, or None. The stdlib `cgi` module is gone
    (3.13), so the MIME parser reads the form, as it reads any multipart message."""
    if not content_type.lower().startswith("multipart/form-data"):
        return None
    msg = BytesParser(policy=email_policy).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\n\r\n" + body
    )
    if not msg.is_multipart():
        return None
    for part in msg.iter_parts():
        if part.get_param("name", header="content-disposition") == "file":
            payload = part.get_payload(decode=True)
            return payload if isinstance(payload, bytes) and payload else None
    return None


# Dictation's live words (`Handler._live`). One call carries at most a few seconds of audio; the
# api sends a fraction of a second at a time.
LIVE_PATH = "/stt/live"
LIVE_MAX_BYTES = 16000 * 2 * 10


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, body: bytes, ctype: str, timing: str = "") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if timing:
            self.send_header("X-TTS-Timing", timing)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            self._send(200, b"ok", "text/plain")
        elif path == "/tts/voices":
            self._send(200, json.dumps({"voices": tts_voices()}).encode(), "application/json")
        elif path == "/tts/health":
            self._send(200, json.dumps(tts_health()).encode(), "application/json")
        elif path == "/tts/silence":
            self._send(200, _silence_wav(600), "audio/wav")
        elif path == "/tts":
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            text = qs.get("text", [""])[0][:TTS_CHUNK_CAP]
            if not text.strip():
                self._send(400, b"no text", "text/plain")
                return
            lead_ms = None
            try:
                raw = qs.get("lead", [None])[0]
                if raw is not None:
                    lead_ms = max(0, min(2000, int(raw)))
            except (TypeError, ValueError):
                lead_ms = None
            speed = None
            try:
                raw = qs.get("speed", [None])[0]
                if raw is not None:
                    speed = max(0.5, min(2.0, float(raw)))
            except (TypeError, ValueError):
                speed = None
            trail_ms = None
            try:
                raw = qs.get("trail", [None])[0]
                if raw is not None:
                    trail_ms = max(0, min(3000, int(raw)))
            except (TypeError, ValueError):
                trail_ms = None
            pitch = None
            try:
                raw = qs.get("pitch", [None])[0]
                if raw is not None:
                    pitch = max(-KOKORO_PITCH_MAX_ST, min(KOKORO_PITCH_MAX_ST, float(raw)))
            except (TypeError, ValueError):
                pitch = None
            raw = qs.get("chorus", [None])[0]
            chorus = None if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")
            raw = qs.get("robot", [None])[0]
            robot = None if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")
            stream = qs.get("stream", [""])[0] == "1"
            out = tts_render(
                text, qs.get("voice", [""])[0], lead_ms, speed, trail_ms, pitch, chorus, robot,
                stream=stream,
            )
            self._send_render(out, lead_ms, trail_ms)
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/tts/clone":
            self._clone()
            return
        if self.path.split("?", 1)[0] == "/tts/design":
            self._design()
            return
        if self.path.split("?", 1)[0] == "/mouth":
            self._mouth()
            return
        if self.path.split("?", 1)[0] == "/tag":
            self._tag()
            return
        if self.path.split("?", 1)[0] == "/matte":
            self._matte()
            return
        if self.path.split("?", 1)[0] == "/voiceprint":
            self._voiceprint()
            return
        if self.path.split("?", 1)[0] == "/voiceturns":
            self._voiceturns()
            return
        if self.path.split("?", 1)[0] == "/v1/audio/transcriptions":
            self._transcribe()
            return
        live = self.path.split("?", 1)[0]
        if live == LIVE_PATH or live.startswith(LIVE_PATH + "/"):
            self._live()
            return
        # The app pushes {"kind": "tts_debug", "on": bool} while a debug-console token is
        # live, switching on the verbose per-clip trace. Latched like the wall's flags.
        if self.path.split("?", 1)[0] != "/event":
            self._send(404, b"not found", "text/plain")
            return
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 16384)
            ev = json.loads(self.rfile.read(n) if n > 0 else b"{}")
        except (ValueError, OSError):
            self._send(400, b"bad request", "text/plain")
            return
        kind = ev.get("kind") if isinstance(ev, dict) else None
        if kind == "tts_debug":
            _tts_debug[0] = bool(ev.get("on"))
            self._send(204, b"", "text/plain")
        else:
            self._send(400, b"unknown kind", "text/plain")

    def _clone(self) -> None:
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        # Past the cap the body is not read, so the connection cannot be reused.
        if n <= 0 or n > CLONE_MAX_B64 + 64 * 1024:
            self.close_connection = True
            self._send(413 if n > 0 else 400, b"bad clone request", "text/plain")
            return
        req = parse_clone_request(self.rfile.read(n))
        if req is None:
            self._send(400, b"bad clone request", "text/plain")
            return
        self._send_render(clone_wav(**req), req["lead_ms"], req["trail_ms"])

    def _design(self) -> None:
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n <= 0 or n > 16 * 1024:
            self.close_connection = True
            self._send(413 if n > 0 else 400, b"bad design request", "text/plain")
            return
        req = parse_design_request(self.rfile.read(n))
        if req is None:
            self._send(400, b"bad design request", "text/plain")
            return
        wav = design_wav(*req)
        if wav is None:
            self._send(503, b"voice design unavailable", "text/plain")
        else:
            self._send(200, wav, "audio/wav", timing=_timing_header())

    def _send_render(
        self, out: bytes | Iterator[bytes] | None, lead_ms: int | None, trail_ms: int | None
    ) -> None:
        if out is None:
            self._send(503, b"tts unavailable", "text/plain")
        elif isinstance(out, bytes):
            self._send(200, out, "audio/wav", timing=_timing_header())
        else:
            self._send_stream(out, LEAD_MS if lead_ms is None else lead_ms,
                              KOKORO_TRAIL_MS if trail_ms is None else trail_ms)

    def _send_stream(self, pcm: Iterator[bytes], lead_ms: int, trail_ms: int) -> None:
        """A streamed render as a chunked WAV: the header and the lead now, Gufo's frames as they
        come, the trail last. Padding is added here, as _pad adds it to a whole clip."""

        def chunk(data: bytes) -> None:
            if data:
                self.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()

        def silence(ms: int) -> bytes:
            return b"\x00\x00" * int(QWEN_PCM_RATE * max(ms, 0) / 1000)

        sent = 0
        try:
            # A listener that stops reading must not hold this thread and Gufo's render forever.
            self.connection.settimeout(QWEN_TIMEOUT_S)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-store")
            # Sent before the render ends: it carries `first_ms`; the whole line is logged.
            self.send_header("X-TTS-Timing", _timing_header())
            self.end_headers()
            chunk(stream_wav_header(QWEN_PCM_RATE) + silence(lead_ms))
            for data in pcm:
                chunk(data)
                sent += len(data)
            # Whole samples before the trail, so it can't shift the clip by a byte.
            chunk(b"\x00" * (sent % 2) + silence(trail_ms))
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except OSError:
            # The listener stopped or stalled (a skip, a closed page): stop rendering for nobody.
            self.close_connection = True
        finally:
            close = getattr(pcm, "close", None)
            if close is not None:
                close()

    def _mouth(self) -> None:
        """A narration line's mouth cues: the WAV as the body, its words as `?text=`.
        `{"cues": [...]}`; 503 when neither the aligner nor Rhubarb is baked, 422 when no read
        worked."""
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n <= 0 or n > MOUTH_MAX_BYTES:
            self.close_connection = True
            self._send(413 if n > MOUTH_MAX_BYTES else 400, b"bad clip", "text/plain")
            return
        raw = self.rfile.read(n)
        if not (rhubarb_available() or aligner_available()):
            self._send(503, b"lip sync unavailable", "text/plain")
            return
        qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        text = (qs.get("text") or [""])[0]
        try:
            cues = mouth_cues(raw, text)
        except Exception as exc:  # noqa: BLE001 - a failed read is a 422, never a dead server
            print(f"[mouth] lip sync failed: {exc}", file=sys.stderr)
            cues = None
        if cues is None:
            self._send(422, b"no mouth cues", "text/plain")
            return
        self._send(200, json.dumps({"cues": cues}).encode(), "application/json")

    def _tag(self) -> None:
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n <= 0 or n > TAG_MAX_BYTES:
            self._send(413 if n > TAG_MAX_BYTES else 400, b"bad clip", "text/plain")
            return
        raw = self.rfile.read(n)
        try:
            tags = tag_wav(raw)
        except Exception as exc:  # noqa: BLE001 — a failed tag is a 503, never a dead server
            print(f"[tag] tagging failed: {exc}", file=sys.stderr)
            tags = None
        if tags is None:
            self._send(503, b"tagger unavailable", "text/plain")
            return
        self._send(200, json.dumps({"tags": tags}).encode(), "application/json")

    def _matte(self) -> None:
        """A puppet face's cutout: MATTE_SIDE² raw RGB bytes in, as many coverage bytes out.
        400 for any other size, 503 when the model is not baked or failed."""
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n != MATTE_SIDE * MATTE_SIDE * 3:
            self.close_connection = True
            self._send(400, b"send a 1024x1024 RGB picture", "text/plain")
            return
        out = matte(self.rfile.read(n))
        if out is None:
            self._send(503, b"cutout unavailable", "text/plain")
            return
        self._send(200, out, "application/octet-stream")

    def _voiceprint(self) -> None:
        """A WAV clip's voiceprint: `{"voiceprint": [512 floats], "seconds": s}`. 422 for a clip
        too short to know a voice by (or not a 16-bit WAV), 503 when the model is not baked."""
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n <= 0 or n > TAG_MAX_BYTES:
            self.close_connection = True
            self._send(413 if n > TAG_MAX_BYTES else 400, b"bad clip", "text/plain")
            return
        raw = self.rfile.read(n)
        if voiceprint is None or not voiceprint.available():
            self._send(503, b"voiceprints unavailable", "text/plain")
            return
        samples = _wav_samples(raw)
        try:
            vp = voiceprint.voiceprint(samples, debug=_tts_debug[0]) if samples else None
        except Exception as exc:  # noqa: BLE001 — a failed print is a 503, never a dead server
            print(f"[voice] voiceprint failed: {exc}", file=sys.stderr)
            self._send(503, b"voiceprint failed", "text/plain")
            return
        if vp is None:
            # A baked model that would not load reads as unavailable, not as a short clip.
            code = 422 if voiceprint.ready() else 503
            self._send(code, b"no voiceprint", "text/plain")
            return
        seconds = round(len(samples or []) / CED_RATE, 2)
        body = json.dumps({"voiceprint": vp, "seconds": seconds}).encode()
        self._send(200, body, "application/json")

    def _voiceturns(self) -> None:
        """Who spoke when in a WAV clip (`voiceprint.turns`), each voice with the tagger's man /
        woman / child guess from its own stretches: `{"voices": [{"voiceprint", "kind"}],
        "turns": [{"start", "end", "voice"}], "seconds"}`. 422 / 503 as `/voiceprint`."""
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n <= 0 or n > TAG_MAX_BYTES:
            self.close_connection = True
            self._send(413 if n > TAG_MAX_BYTES else 400, b"bad clip", "text/plain")
            return
        raw = self.rfile.read(n)
        if voiceprint is None or not voiceprint.available():
            self._send(503, b"voiceprints unavailable", "text/plain")
            return
        samples = _wav_samples(raw)
        try:
            got = voiceprint.turns(samples, debug=_tts_debug[0]) if samples else None
        except Exception as exc:  # noqa: BLE001 — a failed read is a 503, never a dead server
            print(f"[voice] voice turns failed: {exc}", file=sys.stderr)
            self._send(503, b"voice turns failed", "text/plain")
            return
        if got is None:
            code = 422 if voiceprint.ready() else 503
            self._send(code, b"no voiceprint", "text/plain")
            return
        voices = []
        for i, vp in enumerate(got["voices"]):
            mine = [t for t in got["turns"] if t["voice"] == i]
            try:
                kind = _voice_kind(samples or [], mine)
            except Exception as exc:  # noqa: BLE001 — no guess, never a dropped connection
                print(f"[voice] voice kind failed: {exc}", file=sys.stderr)
                kind = ""
            voices.append({"voiceprint": vp, "kind": kind})
        seconds = round(len(samples or []) / CED_RATE, 2)
        body = json.dumps({"voices": voices, "turns": got["turns"], "seconds": seconds}).encode()
        self._send(200, body, "application/json")

    def _live(self) -> None:
        """Dictation's live words (`stt_live`): `POST /stt/live` opens a phrase and answers its
        id; `POST /stt/live/<id>` hears the next 16 kHz mono s16 audio and answers the words so
        far; `POST /stt/live/<id>/end` hears the last of it and answers the whole phrase's words,
        and the phrase is gone. Each answer is `{"text"}` (`{"id"}` for the open); 404 for a
        phrase that is not open, 503 when the model is not there or busy past its wait."""
        parts = self.path.split("?", 1)[0][len(LIVE_PATH) :].strip("/").split("/")
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n < 0 or n > LIVE_MAX_BYTES:
            self.close_connection = True
            self._send(413 if n > LIVE_MAX_BYTES else 400, b"bad audio", "text/plain")
            return
        pcm = self.rfile.read(n) if n else b""
        if parts == [""]:
            key = stt_live.open_session()
            if key is None:
                self._send(503, b"live stt unavailable", "text/plain")
            else:
                self._send(200, json.dumps({"id": key}).encode(), "application/json")
            return
        if len(parts) > 2 or (len(parts) == 2 and parts[1] != "end") or not parts[0].isalnum():
            self._send(404, b"not found", "text/plain")
            return
        last = len(parts) == 2
        text = stt_live.finish(parts[0], pcm) if last else stt_live.feed(parts[0], pcm)
        if text is None:
            self._send(503, b"live stt unavailable", "text/plain")
            return
        self._send(200, json.dumps({"text": text}).encode(), "application/json")

    def do_DELETE(self) -> None:  # noqa: N802
        """A phrase given up on (`/stt/live/<id>`): its session is let go at once."""
        path = self.path.split("?", 1)[0]
        if not path.startswith(LIVE_PATH + "/"):
            self._send(404, b"not found", "text/plain")
            return
        stt_live.drop(path[len(LIVE_PATH) + 1 :])
        self._send(204, b"", "text/plain")

    def _transcribe(self) -> None:
        """OpenAI's audio transcription route, answered by Parakeet in the verbose_json shape.
        The form's `model`, `language` and `response_format` (and a stale client's whisper
        `audio_ctx`) are accepted and ignored: Parakeet v2 is English only and always answers
        with words."""
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if n <= 0 or n > stt_parakeet.MAX_UPLOAD_BYTES:
            code = 413 if n > stt_parakeet.MAX_UPLOAD_BYTES else 400
            # The body is left unread, so this connection cannot carry another request.
            self.close_connection = True
            self._send(code, b"bad upload", "text/plain")
            return
        try:
            audio = multipart_file(self.headers.get("Content-Type", ""), self.rfile.read(n))
        except (ValueError, LookupError, OSError):
            audio = None
        if audio is None:
            self._send(400, b"no file field", "text/plain")
            return
        try:
            body = stt_parakeet.transcribe(audio, debug=_tts_debug[0])
        except Exception as exc:  # noqa: BLE001 — a failed clip is a 503, never a dead server
            print(f"[stt] transcription failed: {exc}", file=sys.stderr)
            body = None
        if body is None:
            self._send(503, b"stt unavailable", "text/plain")
            return
        self._send(200, json.dumps(body).encode(), "application/json")

    def log_message(self, *args) -> None:  # quiet; runs as a background service
        pass


def main() -> None:
    host = os.environ.get("BRAIN_TTS_HOST", "0.0.0.0")
    port = int(os.environ.get("BRAIN_TTS_PORT", "8801"))
    server = ThreadingHTTPServer((host, port), Handler)
    installed = ", ".join(tts_voices()) or "none (kokoro not provisioned — device voice fallback)"
    print(f"kokoro tts server on http://{host}:{port}/  (voices: {installed})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
