"""The GrowBot creature's model lane: an OpenAI chat proxy to the box's own engine.

docs/plans/GROWBOT_PLAN.md §2. The sidecar's `/api/llm[-stream]?target=openrouter` shim lands
here, so the stock app's think lane (text, and camera frames as `image_url` parts) runs on the
box and nothing leaves the house. The retired jcode proxy's shape, not its routes or token:
residency makes room for the model before the gateway would load it on demand (the sidecar never
talks to llama-swap itself), the request is held to the GrowBot role's cap on a pooled engine.

The box, not the page, picks the model. Upstream's app names a different model per lane (fast,
active, dream) and runs on a LAN phone, so honoring its names would let vendored page code
cold-swap the box many times a minute. Every turn runs on one creature model (the first
installed vision model of the serving engine, else its first model), and `/models` lists only
that one, so the sidecar's lanes all agree. Where a turn could swap (an engine with no slot
pool) it takes jcode's swap lock, the box-wide one-model-at-a-time rule; on a pooled engine
nothing swaps, so its own lock keeps a robot's one-line reply from queueing behind a long
coding turn.

Every turn is written to the call log (`jbrain.growbot.calls`, migration 0260) once its reply
has passed through: the request as sent, the reply, and where the time went (the lock, the
admission, the engine's first byte and first word, its prefill and decode), so a slow creature
can be read stage by stage from the debug API. The write runs after the turn, off its path.

Authenticated by `growbot.token` (api/internal_auth.py) and mounted under `/internal`, which
Caddy never routes. Unlike jcode, the box picks the reasoning level: the creature answers in
a sentence many times a minute, and a hybrid reasoner left at its template default thinks for
thousands of tokens first.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import time
from typing import TYPE_CHECKING, Any, Final, cast

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from jbrain import model_calls
from jbrain.api.internal_auth import require_growbot
from jbrain.db.session import SessionContext
from jbrain.growbot.calls import CallLog, CallRecord, ReplyCollector, redact_images
from jbrain.growbot.faces import Seen
from jbrain.growbot.faces import annotate as annotate_faces
from jbrain.growbot.voices import Match, Voices
from jbrain.llm import engine as engines
from jbrain.llm import gpu_guard, gufo_cache, local_catalog
from jbrain.llm.openai_compat import apply_local_reasoning, frames_as_pictures
from jbrain.llm.openai_slot_fit import (
    context_length_exceeded,
    error_bytes,
    fit_openai_request,
    prompt_chars,
)
from jbrain.llm.residency import ResidencyError
from jbrain.llm.retry import refuses_video
from jbrain.llm.slot_roles import GROWBOT_ROLE, SlotCapError
from jbrain.settings_store import GROWBOT_AWAKE_S
from jbrain.vision.rapidocr import FacePrint, face_prints

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

log = logging.getLogger(__name__)

# Why a creature's call ran, as Box vitals lists it.
_CREATURE_PURPOSE = {
    "": "Choosing its next move",
    "replay": "Replaying a past turn",
    "warm": "Warming its prompt cache",
}

router = APIRouter(prefix="/growbot/llm/v1", dependencies=[Depends(require_growbot)])

# The face step's whole budget: a warm pass is tens of milliseconds, a cold sidecar loads two
# nets first, and past this the turn goes on without the faces rather than waiting.
FACES_BUDGET_S: Final = 1.5

# A cold swap to the creature's model adds tens of seconds before the first token.
_TIMEOUT = httpx.Timeout(600.0)
# Upstream's measured turn is ~10-25 reply tokens; this leaves a long answer room without
# booking a coder's budget against the pool. Also the ceiling: on an engine with no pool
# nothing else would bound what the page asks for.
DEFAULT_MAX_TOKENS: Final = 1024
_BUDGET_KEYS: Final = ("max_tokens", "max_completion_tokens")
# The fields an OpenAI chat turn needs. Everything else llama-server would honor (grammars,
# `n_probs`, `logit_bias`, `cache_prompt`, sampler chains, tools) costs the box work the
# creature never asks for, or defeats the pinned prefix, so it is dropped.
_FIELDS: Final = frozenset(
    {
        "model",
        "messages",
        "stream",
        "stream_options",
        "max_tokens",
        "max_completion_tokens",
        "temperature",
        "top_p",
        "stop",
        "reasoning_effort",
        "reasoning",
    }
)
# A dream is held to a JSON object by the engine itself. The box drops the page's own
# `response_format` with the rest above, so one slip from the model (a list left open, owner
# 2026-12-28) made the whole dream unreadable, and the page dropped it: no picture, no diary
# summary, no facts. A turn stays free, as it was: it streams its `say` first and pays no
# grammar's cost; a dream is buffered and never read until whole. Measured on the box's model on
# that dream's own prompt: three of three came back valid, at no cost a run could tell apart.
DREAM_FORMAT: Final = {
    "type": "json_schema",
    "json_schema": {"name": "dream", "schema": {"type": "object"}, "strict": True},
}
# The sidecar's dream for later says so (`x-growbot-dream`), and so does the page's own dream,
# which is still his conversation for the cache (`x-growbot-page-dream`).
_DREAM_HEADERS: Final = ("x-growbot-dream", "x-growbot-page-dream")
# A camera frame is tens of KiB; this bounds one inline image's base64 text.
MAX_IMAGE_CHARS: Final = 4 * 1024 * 1024
# The picture floor, in tokens, the creature's frames are encoded to (Flash-Next's engine
# reads it per request: deploy/apply-llama-image-floor.sh). The box serves a 2048 floor so a
# note photo keeps its fine print; the creature's 320 px camera frame is ~75 tokens of real
# detail, and that floor blew it up to ~2,100, three frames a turn, ~33 s of prefill (owner,
# 2026-11-12). 256 still upscales a frame a little, so nothing it shows is lost. The page
# cannot set it: the field is not in _FIELDS.
CREATURE_IMAGE_MIN_TOKENS: Final = 256
# The levels a client may ask for; anything else, or none, runs with thinking off.
_LEVELS: Final = frozenset({"none", "low", "medium", "high"})
_DEFAULT_LEVEL: Final = "none"
# An image must arrive inline. llama-server fetches a remote `image_url` itself, so a URL here
# would let the creature's page make the box request any address it names (SSRF from the box).
_INLINE_IMAGE: Final = re.compile(r"^data:image/[A-Za-z0-9.+-]+;base64,")
_PART_TYPES: Final = frozenset({"text", "image_url", "input_video"})
# A short clip (growbot-clip.js, GROWBOT_CLIP_PLAN W3) as Gufo takes one: its frames, inline,
# at a rate. Twelve frames is the page's own cap; the rest is room for a longer one.
MAX_VIDEO_FRAMES: Final = 24
_VIDEO_FPS: Final = (0.5, 8.0)
# One frame of the page's clip as growbot-clip.js labels it: the eye, its place in the clip, the
# clip's length, and on the last frame how long ago it ended.
_CLIP_LABEL: Final = re.compile(
    r"^\[camera clip \((?P<eye>[^()]*)\) \u2014 frame (?P<k>\d{1,3}) of (?P<n>\d{1,3}), "
    r"(?P<at>\d+(?:\.\d+)?) s into (?P<len>\d+(?:\.\d+)?) s(?P<ended>, ended [^\]]+)?\]$"
)
# Who a turn was for, as the sidecar names it from the phone's session; only for the log.
_PERSONA_RE: Final = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_ROBOT_RE: Final = re.compile(r"^gb-[A-Za-z0-9]{1,32}$")
_SYSTEM_OWNER: Final = SessionContext(principal_kind="owner")
# The log writes in flight, held so the loop does not collect one before it lands.
_WRITES: set[asyncio.Task[None]] = set()


def _header(request: Request, name: str, pattern: re.Pattern[str]) -> str:
    value = request.headers.get(name, "")
    return value if pattern.fullmatch(value) else ""


def _quietly(fn: Any, *args: Any) -> None:
    """Run a call-log step that must never cut the reply: before this log the relay passed
    the engine's bytes through untouched, and an odd chunk still must."""
    try:
        fn(*args)
    except Exception:  # noqa: BLE001 - the log never fails a turn
        log.warning("growbot-llm call log could not read the reply", exc_info=True)


# How often the lane re-stamps the creature as talking (settings_store GROWBOT_AWAKE_S): a
# turn a few seconds apart needs no database write each time.
_AWAKE_RESTAMP_S: Final = 60.0
# A creature left running talks to itself every minute or so, which would hold the worker (its
# ingest, OCR and nightly jobs too) for as long as the phone stays on. So a hold lasts at most
# _AWAKE_HOLD_MAX_S at a stretch, then the lane stops stamping for _AWAKE_BREAK_S: the last
# stamp lapses GROWBOT_AWAKE_S in, and the worker has the rest of the break to catch up.
_AWAKE_HOLD_MAX_S: Final = 1200.0
_AWAKE_BREAK_S: Final = 600.0


def _mark_awake(request: Request) -> None:
    """Tell the worker a creature is talking, so it holds its background model work."""
    state = request.app.state
    store = getattr(state, "settings_store", None)
    last = getattr(state, "growbot_awake_stamped", None)
    now = time.monotonic()
    if store is None or (isinstance(last, float) and now - last < _AWAKE_RESTAMP_S):
        return
    if now < getattr(state, "growbot_awake_break_until", 0.0):
        return
    since = getattr(state, "growbot_awake_since", None)
    # A failed stamp clears `last` to retry, which must not restart the streak and its cap.
    if not isinstance(since, float) or (isinstance(last, float) and now - last > GROWBOT_AWAKE_S):
        since = state.growbot_awake_since = now
    if now - since >= _AWAKE_HOLD_MAX_S:
        state.growbot_awake_break_until = now + _AWAKE_BREAK_S
        state.growbot_awake_since = None
        return
    state.growbot_awake_stamped = now

    async def stamp() -> None:
        try:
            await store.mark_growbot_awake(_SYSTEM_OWNER)
        except Exception:  # noqa: BLE001 - priority is a nicety; the turn never waits on it
            log.warning("growbot-llm could not mark the creature awake", exc_info=True)
            state.growbot_awake_stamped = None

    task = asyncio.create_task(stamp())
    _WRITES.add(task)
    task.add_done_callback(_WRITES.discard)


def log_call(request: Request, rec: CallRecord) -> None:
    """Write `rec` to the call log in the background: a turn never waits on its own log line,
    and a failed write costs a warning, never the turn."""
    calls: CallLog | None = getattr(request.app.state, "growbot_calls", None)
    if calls is None:
        return

    async def write() -> None:
        try:
            await calls.record(_SYSTEM_OWNER, rec)
        except Exception:  # noqa: BLE001 - the log never fails a turn
            log.warning("growbot-llm call log write failed", exc_info=True)

    task = asyncio.get_running_loop().create_task(write())
    _WRITES.add(task)
    task.add_done_callback(_WRITES.discard)


def _unsafe_part(messages: list[Any]) -> str | None:
    """Why a message content part may not be forwarded, or None when every part is plain text,
    an inline image or a clip of inline frames. Anything else (a remote image, a video
    container or URL, a file part) is refused."""
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for part in content:
            kind = part.get("type") if isinstance(part, dict) else None
            if kind not in _PART_TYPES:
                return f"content part {kind!r} is not accepted"
            if kind == "input_video":
                why = _unsafe_video(part.get("input_video"))
                if why is not None:
                    return why
                continue
            if kind != "image_url":
                continue
            image = part.get("image_url")
            why = _unsafe_image(image.get("url") if isinstance(image, dict) else image)
            if why is not None:
                return why
    return None


def _unsafe_image(url: object) -> str | None:
    if not isinstance(url, str) or not _INLINE_IMAGE.match(url):
        return "images must be inline data:image/...;base64, URLs"
    if len(url) > MAX_IMAGE_CHARS:
        return "image is too large"
    return None


def _unsafe_video(video: object) -> str | None:
    """Why a clip may not be forwarded: only Gufo's frames shape, every frame an inline image
    (a container would need decoding, and a URL the engine would fetch)."""
    if not isinstance(video, dict):
        return "a video must be its frames and fps"
    frames, fps = video.get("frames"), video.get("fps")
    if not isinstance(frames, list) or not 2 <= len(frames) <= MAX_VIDEO_FRAMES:
        return f"a video must be 2 to {MAX_VIDEO_FRAMES} frames"
    if isinstance(fps, bool) or not isinstance(fps, int | float):
        return "a video needs its fps"
    if not _VIDEO_FPS[0] <= fps <= _VIDEO_FPS[1]:
        return f"a video's fps must be {_VIDEO_FPS[0]:g} to {_VIDEO_FPS[1]:g}"
    if set(video) - {"frames", "fps"}:
        return "a video carries only frames and fps"
    for url in frames:
        why = _unsafe_image(url)
        if why is not None:
            return why
    return None


def _takes_clips(served: str) -> bool:
    return local_catalog.supports_video(served) and local_catalog.video_as_frames(served)


def _holds_clip(messages: list[Any]) -> bool:
    return any(
        isinstance(p, dict) and p.get("type") == "input_video"
        for m in messages
        if isinstance(m, dict) and isinstance(m.get("content"), list)
        for p in m["content"]
    )


def _clip_run(parts: list[Any], i: int) -> tuple[int, list[str], re.Match[str]] | None:
    """The page's clip starting at `parts[i]`: (parts it spans, its frame URLs, the last
    frame's label), when every one of its n frames is a label then an inline picture, in order."""
    first = _clip_label(parts[i])
    if first is None or first["k"] != "1":
        return None
    n = int(first["n"])
    urls: list[str] = []
    last = first
    for k in range(n):
        at = i + 2 * k
        label = _clip_label(parts[at]) if at + 1 < len(parts) else None
        image = parts[at + 1] if at + 1 < len(parts) else None
        if label is None or int(label["k"]) != k + 1 or label["n"] != first["n"]:
            return None
        if not (isinstance(image, dict) and image.get("type") == "image_url"):
            return None
        ref = image.get("image_url")
        url = ref.get("url") if isinstance(ref, dict) else ref
        if not isinstance(url, str):
            return None
        urls.append(url)
        last = label
    return 2 * n, urls, last


def _clip_label(part: object) -> re.Match[str] | None:
    if not (isinstance(part, dict) and part.get("type") == "text"):
        return None
    text = part.get("text")
    return _CLIP_LABEL.match(text) if isinstance(text, str) else None


def _packed_clips(messages: list[Any]) -> list[Any]:
    """`messages` with each of the page's clips (growbot-clip.js: a label and a picture per
    frame) as one Gufo clip part behind one label. Measured on the box (2026-12-26): the same
    12 frames read as 528 prompt tokens instead of 1,179 and answered as well, since Gufo pairs
    them the way Qwen's vision tower was trained to see motion and writes their times itself.
    The page keeps sending pictures, so every other brain and the blind-lane strip see stills."""
    out: list[Any] = []
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            out.append(message)
            continue
        parts: list[Any] = []
        i = 0
        while i < len(content):
            run = _clip_run(content, i) if _clip_label(content[i]) else None
            if run is None or not 2 <= len(run[1]) <= MAX_VIDEO_FRAMES:
                parts.append(content[i])
                i += 1
                continue
            span, urls, last = run
            length = float(last["len"])
            fps = min(_VIDEO_FPS[1], max(_VIDEO_FPS[0], (len(urls) - 1) / length if length else 4))
            words = f"[camera clip ({last['eye']}) \u2014 {len(urls)} frames over {last['len']} s"
            parts.append({"type": "text", "text": words + f", oldest first{last['ended'] or ''}]"})
            parts.append(
                {"type": "input_video", "input_video": {"frames": urls, "fps": round(fps, 2)}}
            )
            i += span
        out.append({**message, "content": parts} if parts != content else message)
    return out


def _clips_as_stills(messages: list[Any]) -> list[Any]:
    """`messages` with each clip as one picture per pair after its time: what an engine that
    cannot take a clip gets, charged as the clip was."""
    out: list[Any] = []
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list) and any(
            isinstance(p, dict) and p.get("type") == "input_video" for p in content
        ):
            parts: list[Any] = []
            for part in content:
                is_video = isinstance(part, dict) and part.get("type") == "input_video"
                parts.extend(frames_as_pictures(part["input_video"]) if is_video else [part])
            message = {**message, "content": parts}
        out.append(message)
    return out


def _reads_ahead(messages: list[Any]) -> bool:
    """Whether a warm-up is the read-ahead sent while somebody talks, whose turn state comes as a
    user message before the placeholder. The page's seal carries the same header but follows
    every reply, his own remarks' included, and ends on the history's last answer."""
    before = messages[-2] if len(messages) > 1 else None
    return isinstance(before, dict) and before.get("role") == "user"


def _whole_prompt(collector: ReplyCollector, rec: CallRecord) -> int | None:
    """The tokens the slot holds before the answer. The page streams without asking for usage,
    so `rec.prompt_tokens` is llama-server's `prompt_n`, only what this turn evaluated (a few
    hundred on a warm turn); the slot also holds the `cache_n` it reused."""
    evaluated, reused = collector.engine.get("prompt_n"), collector.engine.get("cache_n")
    if isinstance(evaluated, int) and isinstance(reused, int):
        return evaluated + reused
    return rec.prompt_tokens


def _floor(payload: dict[str, Any]) -> int | None:
    """The picture floor this turn was given, so its pictures are charged at their real size:
    the creature carries a day's small looks (growbot-looks.js), each a few hundred tokens."""
    floor = payload.get("image_min_tokens")
    return floor if type(floor) is int and floor > 0 else None


async def _engine(request: Request) -> engines.Engine:
    active = getattr(request.app.state, "active_engine", None)
    return await active.get() if active is not None else engines.DEFAULT_ENGINE


async def _creature(request: Request) -> local_catalog.LocalModel | None:
    """The one model every creature turn runs on, or None when the engine has none installed.
    Whatever the page names is ignored, so no request can choose what loads on the box."""
    settings = request.app.state.settings
    models = local_catalog.growbot_models(
        getattr(settings, "local_llm_enabled", False),
        getattr(settings, "local_models", []),
        await _engine(request),
    )
    return next((m for m in models if m.supports_vision), models[0] if models else None)


def _client_level(payload: dict[str, Any]) -> str:
    """The reasoning level the app asked for (OpenAI's `reasoning_effort`, or OpenRouter's
    `reasoning.effort`), else thinking off."""
    asked = payload.get("reasoning_effort")
    reasoning = payload.get("reasoning")
    if not isinstance(asked, str) and isinstance(reasoning, dict):
        asked = reasoning.get("effort")
    return asked if isinstance(asked, str) and asked in _LEVELS else _DEFAULT_LEVEL


def _apply_level(payload: dict[str, Any], level: str, served: str) -> None:
    """Put the level on the wire the way the adapter encodes it for the model actually sent,
    after clearing the client's own fields: OpenRouter's `reasoning` object means nothing to
    llama-server."""
    for key in ("reasoning_effort", "reasoning", "chat_template_kwargs"):
        payload.pop(key, None)
    model = local_catalog.get_by_served(served)
    if model is not None and model.supports_reasoning:
        apply_local_reasoning(payload, level)


def _openai_error(status: int, message: str, code: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"message": message, "type": "invalid_request_error", "code": code}},
    )


def _server_error(message: str, code: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": "server_error", "code": code}}


async def _faces(request: Request, messages: list[Any]) -> tuple[list[Any], Seen | None]:
    """The newest look's faces named (jbrain.growbot.faces), within FACES_BUDGET_S; any
    failure, or a slow sidecar, leaves the turn as it came."""
    state = request.app.state
    store = getattr(state, "growbot_voices", None)
    client = getattr(state, "rapidocr", None)
    if store is None or client is None:
        return messages, None
    voices = cast("Voices", store)

    async def prints(picture: bytes) -> Sequence[FacePrint]:
        return await face_prints(client, picture)

    async def rank(vector: Sequence[float]) -> list[Match]:
        return await voices.rank_faces(_SYSTEM_OWNER, vector)

    async def photo(voice_id: str) -> bytes | None:
        return await voices.photo(_SYSTEM_OWNER, voice_id)

    try:
        async with asyncio.timeout(FACES_BUDGET_S):
            # No photo taught yet: nothing to compare, so the sidecar is never woken for it.
            if not await voices.faces_known(_SYSTEM_OWNER):
                return messages, None
            return await annotate_faces(messages, prints=prints, rank=rank, photo=photo)
    except Exception:  # noqa: BLE001 — a face is a nicety; it never fails a turn
        log.info("growbot.faces_skipped", exc_info=True)
        return messages, None


@router.get("/models")
async def list_models(request: Request) -> Response:
    """The creature's model (one, or none), with whether it can see images."""
    model = await _creature(request)
    data = [
        {
            "id": m.served_model,
            "object": "model",
            "created": 0,
            "owned_by": "jbrain",
            "label": m.label,
            "vision": m.supports_vision,
        }
        for m in ((model,) if model is not None else ())
    ]
    return Response(
        content=json.dumps({"object": "list", "data": data}), media_type="application/json"
    )


def system_text(messages: list[Any]) -> str:
    """The turn's system message as text, "" when it has none."""
    first = messages[0] if messages else None
    if not isinstance(first, dict) or first.get("role") != "system":
        return ""
    content = first.get("content")
    if isinstance(content, list):
        content = "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return content if isinstance(content, str) else ""


def system_fingerprint(messages: list[Any]) -> tuple[int, int]:
    """The system message's length and a short hash of it. The engine resumes a creature turn
    only where the system message ends, so a turn that re-read it whole either got a changed
    system text (a new hash) or lost its cache (the same hash): the log tells them apart."""
    text = system_text(messages)
    if not text:
        return 0, 0
    return len(text), int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)


@router.post("/chat/completions")
async def chat_completions(request: Request) -> Response:
    """Forward the app's chat completion to the on-box gateway, admitted by residency, held
    to the GrowBot slot and streamed back verbatim (SSE when the body sets `stream`)."""
    try:
        payload = json.loads(await request.body() or b"{}")
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid JSON body") from None
    return await serve_turn(request, payload)


async def serve_turn(request: Request, payload: Any, *, replay: bool = False) -> Response:
    """One creature turn through the lane. `replay` is a debug re-run of a logged turn
    (api/growbot_calls.py): it runs exactly the same way, and its row is marked so it never
    counts as the creature's own latency."""
    started = time.monotonic()
    gateway_url = getattr(request.app.state.settings, "local_llm_url", "") or ""
    if not gateway_url:
        raise HTTPException(status_code=503, detail="on-box LLM is not configured")
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        raise HTTPException(status_code=400, detail="body must be a chat completion request")

    creature = await _creature(request)
    if creature is None:
        return _openai_error(400, "no on-box model is installed", "model_not_found")
    served = creature.served_model
    unsafe = _unsafe_part(payload["messages"])
    if unsafe is not None:
        return _openai_error(400, unsafe, "invalid_content")
    payload = {k: v for k, v in payload.items() if k in _FIELDS}
    if any(request.headers.get(h) == "1" for h in _DREAM_HEADERS):
        payload["response_format"] = DREAM_FORMAT
    if not _takes_clips(served):
        payload["messages"] = _clips_as_stills(payload["messages"])
    faces_seen = None
    unfaced = payload["messages"]
    if not replay and request.headers.get("x-growbot-warm") != "1":
        payload["messages"], faces_seen = await _faces(request, payload["messages"])
    if _takes_clips(served):
        # After the faces, which name who is in a clip's last frame as in any picture.
        payload["messages"] = _packed_clips(payload["messages"])
        unfaced = _packed_clips(unfaced)
    _chars, images = prompt_chars(payload)
    if images and not local_catalog.supports_vision(served):
        return _openai_error(400, f"{served} cannot see images", "vision_not_supported")
    payload["model"] = served
    if images:
        # The box's own picture floor for this turn's frames, not the served one: see
        # CREATURE_IMAGE_MIN_TOKENS. An engine without the patch ignores the field.
        payload["image_min_tokens"] = CREATURE_IMAGE_MIN_TOKENS
    level = _client_level(payload)
    for key in ("reasoning_effort", "reasoning"):
        payload.pop(key, None)
    budgets = [b for b in (payload.get(k) for k in _BUDGET_KEYS) if type(b) is int]
    for key in _BUDGET_KEYS:
        payload.pop(key, None)
    payload["max_tokens"] = min([DEFAULT_MAX_TOKENS, *(b for b in budgets if b > 0)])
    # Before the lock: a request too long for its slot must not wait a turn to be refused.
    try:
        prompt_tokens = fit_openai_request(
            served, payload, GROWBOT_ROLE, image_floor=_floor(payload)
        )
    except SlotCapError as exc:
        if faces_seen is None:
            return JSONResponse(status_code=400, content=context_length_exceeded(exc))
        # The face line (and a maybe's photo) must never be what tips a turn over its slot.
        payload["messages"], faces_seen = unfaced, None
        try:
            prompt_tokens = fit_openai_request(
                served, payload, GROWBOT_ROLE, image_floor=_floor(payload)
            )
        except SlotCapError as again:
            return JSONResponse(status_code=400, content=context_length_exceeded(again))

    state = request.app.state
    residency = getattr(state, "residency", None)
    # A pooled engine serves one model, so nothing swaps; anywhere else this turn may load a
    # model, and the box loads one at a time under jcode's swap lock.
    pooled = local_catalog.pool_of(served) is not None
    lock = getattr(state, "growbot_llm_lock" if pooled else "jcode_llm_swap_lock", None)
    factory = getattr(state, "growbot_llm_client_factory", None) or httpx.AsyncClient
    stream = bool(payload.get("stream"))
    logged, images, image_bytes = redact_images(payload)
    rec = CallRecord(
        kind="llm",
        ok=True,
        total_ms=0,
        persona_id=_header(request, "x-growbot-persona", _PERSONA_RE) or None,
        robot=_header(request, "x-growbot-robot", _ROBOT_RE),
        model=served,
        images=images,
        image_bytes=image_bytes,
        request={**logged, "reasoning_level": level, **({"replay": True} if replay else {})},
    )
    if faces_seen is not None:
        rec.request["faces"] = faces_seen.row()
    # The page reading a spoken turn ahead while the person talks (apply.py WARM_PATCHES): one
    # token nobody hears, logged apart so it never reads as the creature's own latency. A room
    # noise can start one too, so only a real turn holds the worker's background jobs.
    warmup = not replay and request.headers.get("x-growbot-warm") == "1"
    if warmup:
        # Where a turn could load a model (no slot pool), a noise must not swap one in.
        if not pooled:
            return _openai_error(409, "a warm-up needs a pooled engine", "warmup_unpooled")
        rec.request["warmup"] = True
    # A dream the sidecar runs for him later is a prompt of its own, not his conversation.
    chatting = not replay and request.headers.get("x-growbot-dream") != "1"
    rec.timings["system_chars"], rec.timings["system_hash"] = system_fingerprint(
        payload["messages"]
    )
    collector = ReplyCollector(stream, started)

    def mark(stage: str) -> None:
        rec.timings[stage] = round((time.monotonic() - started) * 1000)

    def failed(why: str) -> None:
        rec.ok = False
        rec.error = rec.error or why

    async def relay() -> AsyncIterator[bytes]:
        nonlocal prompt_tokens
        # Made here, not before the response: a turn canceled before its body starts never
        # runs this generator, and a client made outside it would never be closed.
        client = factory(base_url=gateway_url.rstrip("/"), timeout=_TIMEOUT)
        guard = lock if lock is not None else contextlib.nullcontext()
        # The headers are out by now, so every refusal is written into the body as an OpenAI
        # error: the app shows a cut stream as a broken brain and retries blind.
        if not replay:
            state.growbot_last_turn = time.monotonic()
            if not warmup:
                _quietly(_mark_awake, request)
        try:
            async with guard:
                mark("lock_ms")
                if residency is not None:
                    try:
                        admitted = await residency.ensure_room(served)
                    except (ResidencyError, gpu_guard.GpuBudgetError) as exc:
                        # A deliberate refusal ends the turn here, before the POST that would
                        # make the gateway load the model unadmitted.
                        log.warning("growbot-llm refused model=%s: %s", served, exc)
                        failed(f"refused: {exc}")
                        yield error_bytes(
                            _server_error(str(exc), "model_unavailable"), stream=stream
                        )
                        return
                    except Exception:  # noqa: BLE001 - housekeeping never fails a turn
                        log.warning(
                            "growbot-llm ensure_room failed model=%s", served, exc_info=True
                        )
                        admitted = None
                    if admitted and admitted != served:
                        payload["model"] = admitted
                        if not _takes_clips(admitted):
                            payload["messages"] = _clips_as_stills(payload["messages"])
                        prompt_tokens = fit_openai_request(
                            admitted, payload, GROWBOT_ROLE, image_floor=_floor(payload)
                        )
                mark("admit_ms")
                model = rec.model = str(payload["model"])
                # Judged on the model actually sent, after admission, as jcode's proxy does.
                _apply_level(payload, level, model)
                # Last, over the fit's refusal for every relay, and never from the page's body.
                if chatting:
                    # Waking him counts as talking to him: ranked behind an open chat, his
                    # greeting kept nothing and the owner's first words waited on two more full
                    # reads (box, 2026-12-22: 10 s).
                    woke = request.headers.get("x-growbot-woke") == "1"
                    ahead = warmup and _reads_ahead(payload["messages"])
                    gufo_cache.creature_turn(rec.persona_id, spoken=woke or ahead)
                    gufo_cache.note_creature_size(rec.persona_id, prompt_tokens)
                    payload["cache_ram"] = gufo_cache.keeps_creature(model, rec.persona_id)
                    if stream:
                        # The page draws how far a long read has got (growbot-status.js).
                        payload["return_progress"] = True
                for attempt in range(2):
                    async with (
                        model_calls.track(
                            model_calls.CREATURE,
                            "replay" if replay else "warm-up" if warmup else "think",
                            model=model,
                            persona_id=rec.persona_id,
                            robot=rec.robot,
                            kind="Creature",
                            ref=f"persona:{rec.persona_id}" if rec.persona_id else "",
                            purpose=_CREATURE_PURPOSE[
                                "replay" if replay else "warm" if warmup else ""
                            ],
                        ) as call,
                        client.stream("POST", "/chat/completions", json=payload) as upstream,
                    ):
                        status = getattr(upstream, "status_code", 200)
                        mark("first_byte_ms")
                        refused = (
                            status == 400
                            and attempt == 0
                            and _holds_clip(payload["messages"])
                            and refuses_video(
                                status, (await upstream.aread()).decode(errors="replace")
                            )
                        )
                        if refused:
                            # An engine older than Gufo's clip patch refuses the part: the
                            # same turn goes once more with one still per pair, and the
                            # refusal stands for a while (local_catalog.refuse_video). Only
                            # that answer: a busy or failing engine says nothing about clips.
                            call.failed(f"clip refused: gateway HTTP {status}")
                            local_catalog.refuse_video(model)
                            log.warning("growbot-llm video_refused model=%s", model)
                            payload["messages"] = _clips_as_stills(payload["messages"])
                            continue
                        if status >= 400:
                            call.failed(f"gateway HTTP {status}")
                            # The 200 is already out; say it in the body, which the sidecar and
                            # the app read as a failed turn rather than as the creature's words.
                            log.warning("growbot-llm gateway answered %s model=%s", status, model)
                            failed(f"gateway HTTP {status}")
                            body = _server_error(
                                "the on-box model refused the turn", "gateway_error"
                            )
                            yield error_bytes(body, stream=stream)
                            return
                        relayed = model_calls.relayed(upstream, model_calls.Tap(call))
                        async with contextlib.aclosing(relayed) as chunks:
                            async for chunk in chunks:
                                _quietly(collector.feed, chunk)
                                yield chunk
                    break
        except SlotCapError as exc:
            failed(f"slot cap: {exc}")
            yield error_bytes(context_length_exceeded(exc), stream=stream)
        except httpx.HTTPError as exc:
            log.warning("growbot-llm gateway unreachable: %s", exc)
            failed(f"gateway unreachable: {exc}")
            body = _server_error("the on-box model did not answer", "gateway_unavailable")
            yield error_bytes(body, stream=stream)
        except (asyncio.CancelledError, GeneratorExit):
            # The phone went away mid-reply (the server cancels the body); the partial turn
            # is still worth a row, since a hung-up turn is often the slow one.
            failed("phone disconnected")
            raise
        except Exception as exc:
            failed(f"proxy error: {type(exc).__name__}")
            raise
        finally:
            # The row first, all synchronous: inside a canceled scope every await below
            # raises again, so logging after `aclose` would lose exactly the hung-up turns.
            _quietly(collector.finish)
            _quietly(collector.fill, rec)
            rec.total_ms = round((time.monotonic() - started) * 1000)
            if not replay:
                # The quiet window a replay waits for runs from the END of a turn: a cold
                # turn can outlast it.
                state.growbot_last_turn = time.monotonic()
            # Only a turn that reached the engine changed what its session holds.
            if "first_byte_ms" in rec.timings and chatting:
                gufo_cache.note_creature_size(rec.persona_id, _whole_prompt(collector, rec))
            log_call(request, rec)
            await client.aclose()

    media = "text/event-stream" if stream else "application/json"
    return StreamingResponse(relay(), media_type=media, headers={"Cache-Control": "no-cache"})
