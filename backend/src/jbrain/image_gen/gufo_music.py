"""YuE2 songs from Gufo's audio-generation server (docs/plans/YUE2_MUSIC_PLAN.md Y0), reached
through the `gufo-music` service's llama-swap at `/upstream/yue2-3b/…`, which starts the Gufo
process on the first request.

A song is a job: POST creates it, GET reports its phase and progress, `/content` is the WAV and
`/score` the ABC score it planned, DELETE drops its files. The WAV is encoded to MP3 here, so a
YuE2 track is stored like every ACE-Step one.

Stopping is the render core's: it unloads the process through llama-swap, which ends the job with
it. `stop()` is called first, so the poll that then loses its connection reports the stop, never
a failure, and makes no further upstream call (each would start the process again)."""

from __future__ import annotations

import asyncio
import io
import math
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import numpy as np
import soundfile as sf
import structlog

from jbrain.image_gen import stage
from jbrain.image_gen.comfyui import ImageGenError, ImageGenInterrupted, OnProgress
from jbrain.llm.local_gateway import parse_running_states

log = structlog.get_logger()

YUE2_MODEL = "yue2-3b"
# Gufo's own ceiling on a YuE2 song: the model stops on its own before it.
YUE2_MAX_S = 360.0
# The languages YuE2 sings; Gufo takes no language field, so it is checked here.
YUE2_LANGUAGES: frozenset[str] = frozenset({"en", "zh"})
# Whether YuE2's audio keeps its score's tempo, which a bar-line splice (Y3) and a loop (Y4) both
# need. Y1's probe measures it on the box (`audio_bpm` against the score's `Q:`); until then a
# window re-render is refused rather than cut on a grid the music may not follow.
YUE2_BEAT_CHECKED = False

# A song takes minutes. Long enough for a 6 min song planned from scratch on a slow first load,
# short enough that a wedged job ends rather than holding the render lock forever.
DEFAULT_TIMEOUT_S = 1800.0
DEFAULT_POLL_S = 2.0
# One call's bound. The first request of a cold song waits while llama-swap starts Gufo and its
# weights load (its health-check budget is 600 s); a WAV is tens of MB over the music network.
_CALL_TIMEOUT = httpx.Timeout(900.0, connect=10.0)
# A finished job's DELETE only frees tmpfs; it never holds the render lock for long.
_DELETE_TIMEOUT = httpx.Timeout(30.0, connect=5.0)

# The job phases Gufo reports, in order: what the progress bar and the probe's timings read.
PHASES = ("plan", "semantic", "acoustic", "decode")
# What the card says for each, while the bar shows the job's percent.
_PHASE_WORDS = {
    "plan": "Writing the score",
    "semantic": "Composing",
    "acoustic": "Rendering the sound",
    "decode": "Decoding",
}


@dataclass(frozen=True)
class GufoMusicSpec:
    """A YuE2 request. `prompt` already carries any tempo and key as words, since Gufo takes no
    fields for them. `max_duration_s` None lets the model choose, up to `YUE2_MAX_S`."""

    prompt: str
    lyrics: str
    seed: int
    steps: int
    max_duration_s: float | None = None
    score: str = ""
    model: str = YUE2_MODEL
    # Write the score and stop, in about 20 s: no audio (Gufo's `plan_only`, plan Y3's sketch).
    plan_only: bool = False


@dataclass(frozen=True)
class GufoMusicResult:
    """One finished song: the MP3, how long it really is, the ABC score it played, how it ended
    (`complete`, or `truncated` when a token budget cut it), and each phase's seconds as polled."""

    audio: bytes
    duration_s: float
    score: str
    finish: str
    seed: int
    telemetry: dict[str, Any] = field(default_factory=dict)
    phase_seconds: dict[str, float] = field(default_factory=dict)


class GufoMusic(Protocol):
    async def generate(
        self, spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult: ...

    def arm(self) -> None: ...

    def stop(self) -> None: ...


def _error_text(resp: httpx.Response) -> str:
    try:
        error = resp.json().get("error") or {}
    except ValueError:
        return resp.text[:200]
    message = str(error.get("message") or "")
    param = error.get("param")
    return f"{message} ({param})" if param else message


def wav_to_mp3(wav: bytes) -> tuple[bytes, float]:
    """Encode Gufo's WAV as MP3 and return it with its real length in seconds. soundfile's
    wheel bundles a libsndfile that writes MP3 (1.1 and later), the same one `music/loop.py`
    reads tracks with."""
    try:
        data, rate = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
    except (sf.LibsndfileError, RuntimeError) as exc:
        raise ImageGenError(f"Gufo returned audio that isn't a readable WAV: {exc}") from exc
    if rate <= 0 or len(data) == 0:
        raise ImageGenError("Gufo returned an empty song.")
    out = io.BytesIO()
    sf.write(out, np.clip(data, -1.0, 1.0), rate, format="MP3")
    return out.getvalue(), round(len(data) / rate, 2)


def audio_bpm(audio: bytes, bpm_range: tuple[int, int]) -> float | None:
    """The beat the audio itself keeps, for the probe's check of a score's `Q:` against it
    (plan Y1: the stored tempo must match what plays). An onset envelope (the rise in energy
    frame to frame) autocorrelated over the lags `bpm_range` allows. Coarse by design, within
    a few BPM, and blind to whether a half or double tempo is the one a listener taps: the
    probe reports both numbers for a person to judge. None when the audio can't be read or is
    too short to hold four beats."""
    try:
        data, rate = sf.read(io.BytesIO(audio), dtype="float32", always_2d=True)
    except (sf.LibsndfileError, RuntimeError):
        return None
    hop = 512
    mono = data.mean(axis=1)
    frames = len(mono) // hop
    low, high = bpm_range
    frame_rate = rate / hop
    max_lag = int(frame_rate * 60 / low)
    min_lag = max(1, int(frame_rate * 60 / high))
    # Too few frames per beat to read one (no real MP3's rate), or audio that isn't numbers.
    if rate <= 0 or frames < 4 * max_lag or min_lag < 2 or not np.isfinite(mono).all():
        return None
    energy = np.square(mono[: frames * hop]).reshape(frames, hop).sum(axis=1)
    onset = np.maximum(np.diff(np.log1p(energy * 1000.0)), 0.0)
    onset -= onset.mean()
    corr = np.correlate(onset, onset, mode="full")[len(onset) - 1 :]
    # A beat rarely falls on a whole number of frames: its peak spreads over the two lags
    # around it, so each lag is read with its neighbours.
    smooth = np.convolve(corr, np.ones(3), mode="same")
    window = smooth[min_lag : max_lag + 1]
    best = float(window.max())
    if not np.isfinite(best) or best <= 0:
        return None
    # Every multiple of the beat's lag correlates as well as the beat: the shortest lag that
    # comes close to the strongest is the beat, not its half.
    near = min_lag + int(np.flatnonzero(window >= 0.9 * best)[0])
    # The true lag between whole frames: the raw peak beside it, read off the parabola
    # through it and its neighbours.
    lag = near - 1 + int(np.argmax(corr[near - 1 : near + 2]))
    before, at, after = corr[lag - 1], corr[lag], corr[lag + 1]
    bend = before - 2 * at + after
    offset = 0.5 * (before - after) / bend if bend < 0 else 0.0
    return round(60 * frame_rate / (lag + offset), 1)


class GufoMusicGen:
    """The driver. `client` is the app's shared `httpx.AsyncClient`; `monotonic` and `sleep`
    are seams for the tests."""

    def __init__(
        self,
        base_url: str,
        client: httpx.AsyncClient,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        poll_s: float = DEFAULT_POLL_S,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._base = f"{base_url.rstrip('/')}/upstream/{YUE2_MODEL}/v1/audio/music"
        self._client = client
        self._timeout_s = timeout_s
        self._poll_s = poll_s
        self._monotonic = monotonic
        self._sleep = sleep
        self._stopped = False
        # The upstream call in flight, which a Stop cancels: a cold start's first call or a
        # long download would otherwise hold a Stop for minutes.
        self._inflight: asyncio.Future[httpx.Response] | None = None
        # Set when the service stopped answering: no DELETE then, since any call through
        # llama-swap would start the process back up only to drop one job's files.
        self._lost = False

    def arm(self) -> None:
        """Clear the last song's stop. The render core calls it under its lock before it records
        the render as in flight, so a Stop that lands any time after that is never wiped by the
        song's own start: `generate` keeps the flag it finds."""
        self._stopped = False

    def stop(self) -> None:
        """Mark the song in flight as stopped and cancel its call in flight: the song raises
        the stop at once, and the render core's settle then unloads the process."""
        self._stopped = True
        if self._inflight is not None and not self._inflight.done():
            self._inflight.cancel()

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """One upstream call that a Stop can cancel. A cancel from a Stop is the stop; one
        from outside (the request's own task) stays a cancel."""
        self._check_stop()
        call = asyncio.ensure_future(self._client.request(method, url, **kwargs))
        self._inflight = call
        try:
            return await call
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if self._stopped and call.cancelled() and not (task and task.cancelling()):
                raise ImageGenInterrupted("The song was stopped. Nothing was saved.") from None
            raise
        except httpx.HTTPError:
            self._lost = True
            raise
        finally:
            self._inflight = None

    def _check_stop(self) -> None:
        if self._stopped:
            raise ImageGenInterrupted("The song was stopped. Nothing was saved.")

    async def generate(
        self, spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult:
        self._lost = False
        body: dict[str, Any] = {
            "model": spec.model,
            "prompt": spec.prompt,
            "seed": spec.seed,
            "steps": spec.steps,
        }
        if spec.lyrics:
            body["lyrics"] = spec.lyrics
        if spec.max_duration_s is not None:
            body["duration"] = spec.max_duration_s
        if spec.score:
            body["score"] = spec.score
            body["score_format"] = "abc"
        if spec.plan_only:
            body["plan_only"] = True
        # The POST is what starts YuE2's process when it is cold, so it can take a while.
        stage.report("Starting YuE2", before_start=True)
        job = await self._call("POST", "", json=body, expect=202)
        job_id = str(job.get("id") or "")
        if not job_id:
            raise ImageGenError("Gufo answered a song request without a job id.")
        try:
            job, phases = await self._wait(job_id, on_progress)
            wav = b"" if spec.plan_only else await self._download(job_id, "content")
            score = (await self._download(job_id, "score")).decode("utf-8", errors="replace")
        finally:
            # Its files live on the service's small tmpfs; a stopped job's went with the process,
            # as did a lost one's.
            if not self._stopped and not self._lost:
                await self._delete(job_id)
        audio, duration = (b"", 0.0) if spec.plan_only else await asyncio.to_thread(wav_to_mp3, wav)
        gufo = job.get("gufo") or {}
        return GufoMusicResult(
            audio=audio,
            duration_s=duration,
            score=score,
            finish=str(gufo.get("finish") or "complete"),
            seed=_int_or(gufo.get("seed"), spec.seed),
            telemetry=dict(gufo.get("telemetry") or {}),
            phase_seconds=phases,
        )

    async def _wait(
        self, job_id: str, on_progress: OnProgress | None
    ) -> tuple[dict[str, Any], dict[str, float]]:
        started = self._monotonic()
        phases: dict[str, float] = {}
        phase, phase_started = "", started
        while True:
            self._check_stop()
            job = await self._call("GET", f"/{job_id}", expect=200)
            now = self._monotonic()
            gufo = job.get("gufo") or {}
            current = str(gufo.get("phase") or "")
            if current != phase:
                if phase:
                    phases[phase] = round(now - phase_started, 1)
                phase, phase_started = current, now
                if current:
                    stage.report(_PHASE_WORDS.get(current, current.capitalize()))
            status = job.get("status")
            if status == "completed":
                if phase and phase not in phases:
                    phases[phase] = round(now - phase_started, 1)
                return job, phases
            if status in ("failed", "cancelled"):
                error = job.get("error") or {}
                raise ImageGenError(
                    f"YuE2 couldn't make the song: {error.get('message') or status}."
                )
            if on_progress is not None:
                on_progress(_percent(job, gufo), 100, None)
            if now - started > self._timeout_s:
                raise ImageGenError(
                    f"YuE2 didn't finish the song within {self._timeout_s / 60:.0f} minutes."
                )
            await self._sleep(self._poll_s)

    async def _download(self, job_id: str, what: str) -> bytes:
        self._check_stop()
        try:
            resp = await self._send("GET", f"{self._base}/{job_id}/{what}", timeout=_CALL_TIMEOUT)
        except httpx.HTTPError as exc:
            self._check_stop()
            raise ImageGenError(f"Couldn't fetch the song's {what} from Gufo: {exc}") from exc
        if resp.status_code != 200:
            self._lost = self._lost or resp.status_code >= 500
            raise ImageGenError(f"Gufo wouldn't give the song's {what}: {_error_text(resp)}")
        return resp.content

    async def _delete(self, job_id: str) -> None:
        try:
            await self._client.delete(f"{self._base}/{job_id}", timeout=_DELETE_TIMEOUT)
        except httpx.HTTPError:
            log.info("gufo_music.delete_failed", job=job_id, exc_info=True)

    async def _call(
        self, method: str, path: str, *, expect: int, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self._check_stop()
        try:
            resp = await self._send(method, f"{self._base}{path}", json=json, timeout=_CALL_TIMEOUT)
        except httpx.HTTPError as exc:
            # An unload ends the process mid-poll: that is the stop, not a fault.
            self._check_stop()
            raise ImageGenError(f"Couldn't reach YuE2's service: {exc}") from exc
        if resp.status_code != expect:
            self._check_stop()
            self._lost = self._lost or resp.status_code >= 500
            raise ImageGenError(f"YuE2 refused the song: {_error_text(resp)}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ImageGenError("YuE2's service answered with something that isn't JSON.") from exc
        if not isinstance(data, dict):
            raise ImageGenError("YuE2's service answered with something that isn't a job.")
        return data


def _int_or(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _percent(job: dict[str, Any], gufo: dict[str, Any]) -> int:
    """The job's 0-100 progress, from Gufo's step counts when it reports them (exact) and its
    top-level `progress` otherwise. A field of the wrong shape reads as no progress yet rather
    than failing a song that is running."""
    done, total = gufo.get("completed"), gufo.get("total")
    if isinstance(done, int | float) and isinstance(total, int | float) and total > 0:
        return max(0, min(100, round(100 * done / total)))
    value = job.get("progress")
    if isinstance(value, int | float):
        return max(0, min(100, round(value)))
    return 0


# The ABC header lines the stored BPM, key and metre come from (plan §2, "Stored BPM, key,
# metre"). Gufo's score starts with `X:`; these are the field lines that follow it.
_Q = re.compile(
    r'^Q:\s*(?:"[^"]*"\s*)?(?:(\d+)\s*/\s*(\d+)\s*=\s*)?(\d+(?:\.\d+)?)\s*(?:"[^"]*"\s*)?$'
)
_M = re.compile(r"^M:\s*(\S+)\s*$")
_K = re.compile(r"^K:\s*([A-Ga-g])([#b]?)(\s*)([A-Za-z]*)(?![=\w])")
_METRES = {"4/4": "4", "C": "4", "2/4": "2", "C|": "2", "3/4": "3", "6/8": "6"}
# A mode reads as the major or minor that shares its third: Dorian, Phrygian, Aeolian and
# Locrian have a minor third, Ionian, Lydian and Mixolydian a major one.
_MINOR = {"m", "min", "minor", "dor", "phr", "aeo", "loc"}
_MAJOR = {"", "maj", "major", "ion", "lyd", "mix"}
_ENHARMONIC = {"Cb": "B", "Fb": "E", "E#": "F", "B#": "C"}


@dataclass(frozen=True)
class ScoreHeader:
    """What a score's header says, each None when the line is missing or unreadable."""

    bpm: int | None
    keyscale: str | None
    timesignature: str | None


def _tempo(line: str, bpm_range: tuple[int, int]) -> int | None:
    match = _Q.match(line)
    if match is None:
        return None
    num, den, value = match.groups()
    beat = float(value)
    if not math.isfinite(beat):
        return None
    if num is not None and den is not None:
        if int(den) == 0:
            return None
        # A Q:3/8=60 beat is three eighths: 60 of them are 90 quarter notes.
        beat *= int(num) / int(den) * 4
    low, high = bpm_range
    return max(low, min(high, round(beat)))


def _key(line: str) -> str | None:
    match = _K.match(line)
    if match is None:
        return None
    root, accidental, gap, mode = match.groups()
    mode = mode.lower()
    # ABC spells a mode by any prefix of three letters or more ("Dmix", "Ddorian"). A spaced
    # word that is no mode is the next modifier (`K:C treble`, `K:G exp ^f`): the key is
    # major. One run on to the root (`K:Dxyz`) is no key ABC spells.
    stem = mode if mode in _MINOR or mode in _MAJOR else mode[:3]
    if stem in _MINOR:
        quality = "minor"
    elif stem in _MAJOR or gap:
        quality = "major"
    else:
        return None
    # The stored keys spell no Cb, Fb, E# or B#: their enharmonic is the same key.
    name = f"{root.upper()}{accidental}"
    return f"{_ENHARMONIC.get(name, name)} {quality}"


def score_header(score: str, bpm_range: tuple[int, int]) -> ScoreHeader:
    """The tempo (in quarter notes, clamped to `bpm_range`), key and metre from an ABC score's
    header, which ends at its first `K:` line."""
    bpm = keyscale = metre = None
    for raw in score.splitlines():
        line = raw.strip()
        if line.startswith("Q:") and bpm is None:
            bpm = _tempo(line, bpm_range)
        elif line.startswith("M:") and metre is None:
            match = _M.match(line)
            metre = _METRES.get(match[1]) if match else None
        elif line.startswith("K:"):
            keyscale = _key(line)
            break
    return ScoreHeader(bpm=bpm, keyscale=keyscale, timesignature=metre)


class GufoMusicMemoryError(Exception):
    """llama-swap refused or couldn't be reached for an unload."""


class GufoMusicMemory:
    """The render core's handle on YuE2's process: llama-swap's running list and its unload,
    nothing else. It has no load path, so it is not a `LocalGatewayClient` and needs no GPU
    probe: a YuE2 load only ever starts from a song request the core has admitted. The unload
    returns once the process has stopped, which is when its memory and GPU queues come back."""

    def __init__(self, base_url: str, client: httpx.AsyncClient, *, timeout: float = 60.0):
        self._root = base_url.rstrip("/")
        self._client = client
        self._timeout = timeout

    async def running(self) -> bool | None:
        """Whether llama-swap holds YuE2 in any state (a stopping process still holds memory).
        False when nothing answers at all (no such host, the connection refused): the service
        is off, as on a box that never downloaded YuE2, so nothing of it is loaded. None when
        it is there but can't be read (slow, an error), which is no proof YuE2 is gone."""
        try:
            resp = await self._client.get(f"{self._root}/running", timeout=5.0)
            resp.raise_for_status()
            states = parse_running_states(resp.json())
        except httpx.ConnectError:
            return False
        except (httpx.HTTPError, ValueError):
            return None
        return YUE2_MODEL in states

    async def unload(self) -> None:
        try:
            resp = await self._client.post(
                f"{self._root}/api/models/unload/{YUE2_MODEL}", timeout=self._timeout
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise GufoMusicMemoryError(f"YuE2's unload failed: {exc}") from exc

    async def unload_if_running(self) -> bool:
        """Unload YuE2 when llama-swap holds it; a call for a process that isn't there is never
        made. True when an unload was sent; an unreadable service is the error, so the caller
        keeps YuE2 on its list to try again."""
        running = await self.running()
        if running is None:
            raise GufoMusicMemoryError("YuE2's service couldn't be read to unload it.")
        if not running:
            return False
        await self.unload()
        return True
