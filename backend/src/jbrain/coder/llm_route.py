"""`/api/coder/llm/v1`: a Coder sandbox's model calls, as its gateway forwards them
(CODER_SESSIONS_PLAN §3 steps 5 and 8, C1 slice).

It reuses the jcode proxy's core — `ensure_room` under the box-wide swap lock, the jcode
slot role, the executor's engine effort — and differs where a hostile caller makes it:

- **Admission happens before any response header.** The custom response's `__call__` runs
  one producer task that takes the session's queue lock and the swap lock, admits (residency,
  exact sizing, pool placement), opens the upstream, and only then hands the status to the
  sender. The lock is held by that task, not by a body generator (whose `finally` never runs
  when the client leaves before the first chunk), and is released when the UPSTREAM ends:
  the producer reads llama-server at full speed into a capped buffer whatever the reader
  does, so a slow or stalled sandbox can never set how long the box's models are held.
- **Every transient refusal is `503 X-Coder-Hold: busy`**, which the gateway holds and
  retries (C3), as it does `update` (the box is updating: admission closes the moment the
  supervisor reports one) and `reattach` (a restarted api has not reattached the session's
  live turn yet). A refusal that will not clear by itself (code mode holding the box, a
  non-pooled model, a turn past its budget or its grace) is a plain error the owner sees.
- **A turn's budget** (C3): the runner counts the turn's completions (each charged when the
  model starts answering it, so a held `busy` retry costs nothing and an abandoned stream
  still counts) and refuses one past `coder_turn_max_completions` (403, never held), and gets
  each completion's usage for the live context meter. Every in-flight completion is tracked
  per session (`CoderRegistry.streams`), so a turn's close aborts its upstream from the api
  side, and `GET /coder/llm/inflight` tells an update (from inside the api container:
  loopback only) how many are still streaming.
- **The prompt is sized exactly** (llama-server `/apply-template` then `/tokenize`, Gufo's own
  `/v1/chat/completions/input_tokens`, 2 s, under the lock once the model is resident), never
  by the characters/3.7 guess a CJK or emoji prompt beats; a failed count is `busy`, unless
  the engine refuses it outright (4xx/501), which no retry clears and so is a plain error.
  The pool guard places with `wait_s=0` and a call it cannot pin is `busy`, never sent
  unpinned to land on jerv's slot by prefix. The exception is an engine that pins no slots
  (Gufo): every call there floats and shares the engine's one prefix cache with jerv's, so
  the sandbox could time a guessed prefix, an open risk recorded in GUFO_ENGINE_PLAN G3.
- **A session's images** (C6b's screenshots, the images the owner attaches) are
  re-encoded before any admission: each PNG goes to the supervisor's `coder.reencode`,
  which decodes it in a throwaway gVisor container and answers a PNG of its own, and only
  that is sent on. An image the decoder refuses, or any while the session's model has no
  vision, becomes a line of text; a busy or missing decoder is `busy`. The prompt's size
  counts each image at `VISION_MAX_IMAGE_TOKENS`, its ceiling, since the template counts
  it as a marker.
- **Each call's slot is keyed by whose conversation it is** (`slot_key`): the session's agent
  on `coder:<sid>`, `coder-small` and each subagent child (named by OpenCode's own session
  headers) on keys of their own, at most four a session, so a `task` call's child or a title
  never overwrites the agent's cached context.
- **What goes back has `timings` and the cached-token fields stripped**: live sessions share
  one slot's prompt cache, and those numbers would let one probe another's prompts.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import hashlib
import ipaddress
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from jbrain import model_calls
from jbrain.coder import netmode
from jbrain.coder import supervisor as coder_sup
from jbrain.coder.registry import MAX_USAGE_ROWS, TOKEN_RE, CoderRegistry, CoderSession
from jbrain.coder.request_check import (
    DESKTOP_LLM_BODY_CAP,
    DESKTOP_TOOLS_FILE,
    LLM_BODY_CAP,
    PNG_DATA_PREFIX,
    SMALL_ALIAS,
    Checked,
    Refused,
    bearer,
    check_completion,
    parse_object,
    peer_allowed,
    read_capped,
    recorded_tools,
)
from jbrain.llm import engine as engines
from jbrain.llm import gpu_guard, local_catalog, pin_audit
from jbrain.llm.code_proxy import apply_level, apply_replay, engine_efforts, engine_level
from jbrain.llm.drain import LocalAdmissionClosedError
from jbrain.llm.kv_pool_guard import KvPoolBusyError
from jbrain.llm.openai_slot_fit import context_length_exceeded, strip_client_overrides
from jbrain.llm.residency import ResidencyError
from jbrain.llm.router import JCODE_EXECUTOR_TASK
from jbrain.llm.slot_roles import JCODE_ROLE, SlotCapError, admit

if TYPE_CHECKING:
    from jbrain.coder.sessions import TokenRow

log = logging.getLogger(__name__)

router = APIRouter()

HOLD_HEADER: Final = "X-Coder-Hold"
# One completion is bounded by CODER_MAX_TOKENS, far below this; the cap stops a runaway
# upstream from growing the api's buffer while the sender drains it.
RESPONSE_CAP: Final = 32 * 1024 * 1024
# The upstream error body passed back to the sandbox, at most.
_ERROR_CAP: Final = 64 * 1024
TOKENIZE_TIMEOUT_S: Final = 2.0
_TIMEOUT: Final = httpx.Timeout(600.0)

# (served model, payload) -> exact prompt tokens. Injectable on app.state for tests.
Tokenizer = Callable[[str, dict[str, Any]], Awaitable[int]]
# token -> its running session's row (`SandboxRepo.by_token`), on app.state.
TokenLookup = Callable[[str], Awaitable["TokenRow | None"]]
# A screenshot's PNG -> the supervisor's re-encode of it. Injectable on app.state for tests.
Reencoder = Callable[[bytes], Awaitable[bytes]]
# Answers kept per session (re-encoded data URLs, or a refusal's text): more than a
# request ever carries (MAX_IMAGES), and bounded by bytes, since a crafted screenshot's
# re-encode can be far larger than its source.
SCREENSHOT_CACHE: Final = 16
SCREENSHOT_CACHE_BYTES: Final = 48 * 1024 * 1024
# New images (not cached) one session may have re-encoded in a minute; past it, an image is
# left out as text (not cached, so it is asked again later) rather than held as busy.
REENCODES_PER_MINUTE: Final = 12
RATE_REASON: Final = "too many new images this minute; it is sent again once there is room"
REFUSED_IMAGE_TEXT: Final = "[an image left out: {reason}]"
NO_VISION_REASON: Final = "this session's model cannot see images"
IMAGE_TEXT: Final = "[image]"


# OpenCode names the session behind each model call, and a subagent's parent too
# (`x-opencode-session-id`, `x-opencode-parent-session-id`; the gateway forwards both).
SESSION_HEADER: Final = "x-opencode-session-id"
PARENT_HEADER: Final = "x-opencode-parent-session-id"
_OPENCODE_SID: Final = re.compile(r"ses_[A-Za-z0-9]{1,64}")
# Slot keys a session's subagents share: each child its own while there are few, so one
# child's calls never land on another's context, and a bounded number of them, so a
# sandbox naming endless children can never claim more than this many slots.
SUBAGENT_SLOTS: Final = 2


def subagent_child(request: Request) -> str | None:
    """The calling subagent's OpenCode session id, or None for the session's own agent. Set
    by the sandbox, so it only ever chooses among this session's own slot keys."""
    child = request.headers.get(SESSION_HEADER, "")
    parent = request.headers.get(PARENT_HEADER, "")
    if not parent or not _OPENCODE_SID.fullmatch(child) or child == parent:
        return None
    return child


def slot_key(session: CoderSession, *, small: bool, child: str | None) -> str:
    """The conversation a completion's slot is placed by. The session's agent keeps
    `coder:<sid>`; a subagent's calls, and `coder-small`'s titles and summaries, each carry
    another prompt entirely, and on that key would overwrite the agent's cached context, so
    the agent's next call re-read its whole conversation."""
    base = f"coder:{session.sid}"
    if small:
        return f"{base}:small"
    if child is None:
        return base
    keys = session.sub_keys
    index = keys.get(child)
    if index is not None:
        keys.move_to_end(child)
    else:
        if len(keys) >= SUBAGENT_SLOTS:
            _, index = keys.popitem(last=False)
        else:
            index = len(keys)
        keys[child] = index
    return f"{base}:sub{index}"


class Busy(Exception):
    """A transient refusal: answered `503 X-Coder-Hold: busy` (held and retried from C3)."""


def registry(request: Request) -> CoderRegistry:
    reg = getattr(request.app.state, "coder_registry", None)
    if not isinstance(reg, CoderRegistry):
        raise HTTPException(status_code=404)
    return reg


async def gate(request: Request, *, turn: bool = False) -> CoderSession:
    """The outer fences, in order: a gateway peer (else 403; Caddy already 404s these paths
    from outside), then a live token (else 401). Neither reads a cookie.

    A token is the smoke's (in memory) or a session's (`coder_sandboxes`, through the
    SECURITY DEFINER lookup, which resolves only a running session's). A session's completion
    (`turn`) is admitted only while its turn is open; past it the call is refused outright
    (403), never held, so a late call cannot sit in a queue slot between turns."""
    if not peer_allowed(request.client.host if request.client else None):
        raise HTTPException(status_code=403, detail="forbidden")
    reg = registry(request)
    token = bearer(request)
    session = reg.lookup(token)
    if session is not None:
        return session
    lookup: TokenLookup | None = getattr(request.app.state, "coder_token_lookup", None)
    row = await lookup(token) if lookup is not None and TOKEN_RE.fullmatch(token) else None
    if row is None or row.state != "running":
        raise HTTPException(status_code=401, detail="unauthorized")
    if turn and (row.turn_open_until is None or row.turn_open_until <= datetime.now(UTC)):
        raise HTTPException(status_code=403, detail="this Coder session has no open turn")
    if turn:
        runner = getattr(request.app.state, "coder_runner", None)
        reason = runner.hold_reason(row.sid) if runner is not None else None
        if reason is not None:
            raise HTTPException(
                status_code=503,
                detail=f"held: {reason}",
                headers={HOLD_HEADER: reason},
            )
        refusal = runner.admit_completion(row.sid) if runner is not None else None
        if refusal is not None:
            raise HTTPException(status_code=403, detail=refusal)
    session = reg.session_for(row.sid, row.model)
    # Read off the row on every call, so a mode change reaches the next tool call.
    session.network_mode = row.network_mode
    session.extra_hosts = tuple(row.extra_hosts)
    session.repo_host = netmode.repo_host(row.repo_url)
    session.desktop = row.desktop
    session.repo = _repo_name(row.repo_url)
    return session


def _repo_name(url: str | None) -> str:
    """The repo name from its URL (".../JBrain2.git" is "JBrain2"): what Box vitals calls the
    session."""
    if not url:
        return ""
    path = urlsplit(url).path or url
    return path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")


def _count_refusal(session: CoderSession, exc: Refused) -> None:
    if exc.kind == "tool_schema":
        session.stats.tool_schema_refusals += 1
    elif exc.kind == "image":
        session.stats.image_refusals += 1
    else:
        session.stats.other_refusals += 1


@router.get("/coder/llm/v1/models")
async def list_models(request: Request) -> JSONResponse:
    session = await gate(request)
    data = [
        {"id": name, "object": "model", "created": 0, "owned_by": "jbrain"}
        for name in (session.model, SMALL_ALIAS)
    ]
    return JSONResponse({"object": "list", "data": data})


@router.get("/coder/llm/inflight")
async def inflight(request: Request) -> JSONResponse:
    """How many Coder completions are streaming: an update's model unload waits (bounded)
    for none (`jbrain.cli local-llm-unload --wait-for-coder`). A count only, answered to a
    loopback peer alone: the update runs that CLI inside the api container (`compose
    exec`), so no other container, a sandbox's gateway included, can watch Coder's
    traffic through it. Anyone else gets a 404, as Caddy gives the outside."""
    if not loopback(request.client.host if request.client else None):
        raise HTTPException(status_code=404)
    return JSONResponse({"streams": registry(request).inflight})


def loopback(host: str | None) -> bool:
    """The TCP peer is this container itself. uvicorn takes forwarded headers only from
    127.0.0.1, so a peer elsewhere cannot claim loopback."""
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@router.post("/coder/llm/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    session = await gate(request, turn=True)
    try:
        raw = await read_capped(request, DESKTOP_LLM_BODY_CAP if session.desktop else LLM_BODY_CAP)
        payload = await parse_object(raw)
        allowed = getattr(request.app.state, "coder_tools", None) or recorded_tools()
        if session.desktop:
            # The plain set last: a desktop file can never change a plain tool's schema.
            allowed = {**recorded_tools(DESKTOP_TOOLS_FILE), **allowed}
        checked = check_completion(payload, session.model, allowed)
    except Refused as exc:
        _count_refusal(session, exc)
        return JSONResponse(status_code=exc.status, content=exc.body())
    session.stats.image_refusals += checked.left_out
    if checked.images:
        try:
            await fill_screenshots(request, session, checked)
        except Busy as exc:
            session.stats.busy += 1
            head = _error(503, str(exc), "busy")
            return Response(
                content=head.body,
                status_code=503,
                media_type=head.media_type,
                headers={HOLD_HEADER: "busy"},
            )
    session.stats.completions += 1
    number = session.stats.completions
    hooks = session.hooks
    if hooks is not None and hooks.fail_completion == number:
        session.stats.failed = {"completion": number, "status": 500}
        return JSONResponse(
            status_code=500,
            content={"error": {"message": "smoke: injected failure", "type": "server_error"}},
        )
    hold_s = hooks.hold_s if hooks is not None and hooks.hold_completion == number else 0.0
    return CoderCompletion(request, session, checked, number=number, hold_s=hold_s)


def _default_reencoder(request: Request) -> Reencoder | None:
    deps = getattr(request.app.state, "coder_deps", None)
    if deps is None:
        return None

    async def reencode(png: bytes) -> bytes:
        return await coder_sup.reencode(deps.supervisor, deps.token, png)

    return reencode


async def fill_screenshots(request: Request, session: CoderSession, checked: Checked) -> None:
    """Each screenshot's part gets the supervisor's PNG, or a line of text saying why it
    was left out. Raises Busy while the decoder is busy or unreachable (the call is held).
    A session's screenshots are re-encoded one call at a time, so parallel completions
    cannot multiply its claim on the supervisor's two decoders."""
    messages = checked.payload["messages"]
    vision = local_catalog.supports_vision(session.model)
    reencode: Reencoder | None = getattr(request.app.state, "coder_reencode", None)
    reencode = reencode or _default_reencoder(request)
    async with session.screenshot_lock:
        for image in checked.images:
            answer = _ScreenshotAnswer(None, NO_VISION_REASON)
            if vision:
                answer = await _screenshot(session, image.png, reencode)
            content = messages[image.message]["content"]
            if answer.url is not None:
                content[image.part] = {"type": "image_url", "image_url": {"url": answer.url}}
            else:
                session.stats.image_refusals += 1
                text = REFUSED_IMAGE_TEXT.format(reason=answer.reason)
                content[image.part] = {"type": "text", "text": text}


@dataclass(frozen=True)
class _ScreenshotAnswer:
    url: str | None
    reason: str = ""


async def _screenshot(
    session: CoderSession, png: bytes, reencode: Reencoder | None
) -> _ScreenshotAnswer:
    """The answer for one screenshot, from the session's cache or the supervisor. The
    decoder's refusal is cached like a success: OpenCode resends it every call, and
    asking again would start another container for the same answer."""
    key = hashlib.sha256(png).hexdigest()
    cached = session.screenshots.get(key)
    if cached is not None:
        session.screenshots.move_to_end(key)
        return cached
    if reencode is None:
        raise Busy("the image decoder is not wired")
    now = time.monotonic()
    while session.reencodes and session.reencodes[0] <= now - 60:
        session.reencodes.popleft()
    if len(session.reencodes) >= REENCODES_PER_MINUTE:
        return _ScreenshotAnswer(None, RATE_REASON)
    session.reencodes.append(now)
    exc_status = 0
    try:
        out = await reencode(png)
    except coder_sup.CoderSupervisorError as exc:
        # Busy or unreachable clears by itself; anything else is this screenshot's own
        # answer, and holding the call would never change it.
        if exc.status in (503, 504):
            raise Busy(f"the image decoder is unavailable: {exc.detail}") from None
        exc_status = exc.status
        answer = _ScreenshotAnswer(None, exc.detail.removeprefix("supervisor: ")[:200])
    else:
        answer = _ScreenshotAnswer(PNG_DATA_PREFIX + base64.b64encode(out).decode())
    if answer.url is not None or exc_status == 422:
        # Only the decoder's own answer is kept; a 502 (docker, an update's restart, a
        # supervisor error) may not repeat, so the next call asks again.
        session.screenshots[key] = answer
    while len(session.screenshots) > SCREENSHOT_CACHE or (
        len(session.screenshots) > 1 and _cache_bytes(session) > SCREENSHOT_CACHE_BYTES
    ):
        session.screenshots.popitem(last=False)
    return answer


def _cache_bytes(session: CoderSession) -> int:
    return sum(len(a.url or a.reason) for a in session.screenshots.values())


def _without_images(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """The payload with each image part as a short text, for the template and tokenizer
    (which count an image as its marker), and how many there were."""
    count = 0
    messages = copy.deepcopy(payload["messages"])
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for i, part in enumerate(content):
            if part.get("type") == "image_url":
                content[i] = {"type": "text", "text": IMAGE_TEXT}
                count += 1
    return {**payload, "messages": messages}, count


async def exact_prompt_tokens(gateway_url: str, model: str, payload: dict[str, Any]) -> int:
    """The engine's own count of the prompt. Runs through llama-swap's `/upstream/<model>/`
    passthrough, which would load a cold model — so it is called only once `ensure_room` has
    the model resident, under the lock.

    llama-server: the chat template applied, then tokenized as a completion is. Gufo refuses
    that `/tokenize` (it takes `add_special` only at false, 400 otherwise), so every Coder
    call there sat held as `busy` forever; it counts a chat request itself instead, the count
    its own `usage.prompt_tokens` will report."""
    root = gateway_url.rstrip("/").removesuffix("/v1")
    body = {k: v for k, v in payload.items() if k not in ("stream", "stream_options")}
    async with httpx.AsyncClient(timeout=TOKENIZE_TIMEOUT_S) as client:
        if local_catalog.engine_of(model) == engines.GUFO:
            resp = await client.post(
                f"{root}/upstream/{model}/v1/chat/completions/input_tokens", json=body
            )
            resp.raise_for_status()
            count = resp.json()["input_tokens"]
            if not isinstance(count, int) or isinstance(count, bool):
                raise ValueError("input_tokens returned no count")
            return count
        resp = await client.post(f"{root}/upstream/{model}/apply-template", json=body)
        resp.raise_for_status()
        prompt = resp.json()["prompt"]
        resp = await client.post(
            f"{root}/upstream/{model}/tokenize",
            json={"content": prompt, "add_special": True, "parse_special": True},
        )
        resp.raise_for_status()
        tokens = resp.json()["tokens"]
    if not isinstance(tokens, list):
        raise ValueError("tokenize returned no token list")
    return len(tokens)


@dataclass(frozen=True)
class _Head:
    status: int
    media_type: str
    body: bytes | None = None
    hold: bool = False


def _error(status: int, message: str, code: str) -> _Head:
    body = {"error": {"message": message, "type": "server_error", "code": code}}
    return _Head(status, "application/json", json.dumps(body).encode(), hold=code == "busy")


_USAGE_KEYS = frozenset({"prompt_tokens", "completion_tokens", "total_tokens"})


def scrub(chunk: dict[str, Any], usage_out: dict[str, Any]) -> None:
    """Strip what would let one session read another's prompt cache, keeping the numbers
    for this session's own report."""
    timings = chunk.pop("timings", None)
    # Never asked for on a relayed call (`openai_slot_fit`); dropped here too because its
    # counts name what the cache already held.
    chunk.pop("prompt_progress", None)
    if isinstance(timings, dict) and isinstance(timings.get("cache_n"), int):
        usage_out["cached_tokens"] = timings["cache_n"]
    usage = chunk.get("usage")
    if isinstance(usage, dict):
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
            usage_out["cached_tokens"] = details["cached_tokens"]
        for key in ("prompt_tokens", "completion_tokens"):
            if isinstance(usage.get(key), int):
                usage_out[key] = usage[key]
        # An allowlist, not a denylist: another engine (Gufo) may name its cache hits
        # differently, and any field unknown here could carry them.
        for key in [k for k in usage if k not in _USAGE_KEYS]:
            del usage[key]


def scrub_sse_line(line: bytes, usage_out: dict[str, Any]) -> bytes:
    if not line.startswith(b"data:"):
        return line
    data = line[5:].strip()
    try:
        chunk = json.loads(data)
    except ValueError:
        return line
    if not isinstance(chunk, dict):
        return line
    scrub(chunk, usage_out)
    return b"data: " + json.dumps(chunk, separators=(",", ":")).encode()


class CoderCompletion(Response):
    """The response whose `__call__` does the admission; see the module docstring."""

    def __init__(
        self,
        request: Request,
        session: CoderSession,
        checked: Checked,
        *,
        number: int,
        hold_s: float = 0.0,
    ) -> None:
        super().__init__()
        self._request = request
        self._state = request.app.state
        self._session = session
        self._checked = checked
        self._number = number
        self._hold_s = hold_s
        self._buffered = 0
        self._child = subagent_child(request)
        # This completion's Box vitals row, opened as the request goes upstream.
        self._call: model_calls.Call | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        queue: asyncio.Queue[_Head | bytes | None] = asyncio.Queue()
        producer = asyncio.create_task(self._produce(queue))
        streams = registry(self._request)
        streams.track_stream(self._session.sid, producer)
        producer.add_done_callback(lambda t: streams.untrack_stream(self._session.sid, t))

        left = False

        async def watch() -> None:
            # A client that leaves aborts the upstream (and so frees the lock) at once.
            nonlocal left
            while (await receive())["type"] != "http.disconnect":
                pass
            left = True
            producer.cancel()

        watcher = asyncio.create_task(watch())
        started = False
        try:
            while (item := await queue.get()) is not None:
                if isinstance(item, _Head):
                    started = True
                    headers = [(b"content-type", item.media_type.encode())]
                    if item.hold:
                        headers.append((HOLD_HEADER.lower().encode(), b"busy"))
                        # The runner never sees the gateway's retries: told here, so the
                        # owner's screen can say the turn waits for the model.
                        runner = getattr(self._state, "coder_runner", None)
                        if runner is not None:
                            runner.note_busy(self._session.sid)
                    await send(
                        {"type": "http.response.start", "status": item.status, "headers": headers}
                    )
                    if item.body is not None:
                        await send({"type": "http.response.body", "body": item.body})
                        return
                    continue
                self._buffered -= len(item)
                await send({"type": "http.response.body", "body": item, "more_body": True})
            if started:
                await send({"type": "http.response.body", "body": b""})
            elif not left:
                # The producer died before a head (an unexpected error): answer, never hang.
                head = _error(502, "the model call failed before it started", "upstream")
                await send(
                    {
                        "type": "http.response.start",
                        "status": head.status,
                        "headers": [(b"content-type", head.media_type.encode())],
                    }
                )
                await send({"type": "http.response.body", "body": head.body or b""})
        finally:
            watcher.cancel()
            producer.cancel()
            try:
                await producer
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 — already answered 502 above; keep the cause
                log.exception("coder-llm call failed sid=%s", self._session.sid)

    def _put(self, queue: asyncio.Queue[_Head | bytes | None], data: bytes) -> bool:
        """Queue a chunk for the sender; False once the buffer passes its cap."""
        if not data:
            return True
        self._buffered += len(data)
        if self._buffered > RESPONSE_CAP:
            log.warning("coder-llm response over its buffer cap sid=%s", self._session.sid)
            return False
        queue.put_nowait(data)
        return True

    async def _produce(self, queue: asyncio.Queue[_Head | bytes | None]) -> None:
        session = self._session
        try:
            async with session.lock:
                if self._hold_s:
                    session.stats.held = {"completion": self._number, "held_s": self._hold_s}
                    await asyncio.sleep(self._hold_s)
                    session.stats.held["served"] = True
                lock = getattr(self._state, "jcode_llm_swap_lock", None)
                if lock is None:
                    queue.put_nowait(_error(503, "the model lock is not wired", "busy"))
                    return
                async with lock, contextlib.AsyncExitStack() as stack:
                    try:
                        upstream = await self._admit(stack)
                    except Busy as exc:
                        session.stats.busy += 1
                        queue.put_nowait(_error(503, str(exc), "busy"))
                        return
                    except Refused as exc:
                        queue.put_nowait(
                            _Head(exc.status, "application/json", json.dumps(exc.body()).encode())
                        )
                        return
                    except httpx.TransportError as exc:
                        # llama-swap restarting or mid-swap is transient, like any busy.
                        session.stats.busy += 1
                        log.warning("coder-llm upstream unreachable: %s", exc)
                        queue.put_nowait(_error(503, "upstream unreachable", "busy"))
                        return
                    await self._relay(upstream, queue)
        finally:
            queue.put_nowait(None)

    async def _admit(self, stack: contextlib.AsyncExitStack) -> httpx.Response:
        model = self._session.model
        payload = self._checked.payload
        gateway_url = getattr(self._state.settings, "local_llm_url", "") or ""
        if not gateway_url:
            raise Refused(503, "the on-box LLM is not configured", code="not_configured")
        pool = local_catalog.pool_of(model)
        if pool is None:
            raise Refused(409, f"Coder needs a pooled engine; {model} is not one", code="engine")
        residency = getattr(self._state, "residency", None)
        guard = getattr(self._state, "kv_pool_guard", None)
        # An engine whose sessions float (Gufo) takes the call unpinned: no slot to place, no
        # guard to tend it, only the jcode role's cap.
        pins = local_catalog.pins_slots(model)
        if residency is None or (pins and guard is None):
            raise Busy("model admission is not wired")
        try:
            admitted = await residency.ensure_room(model)
        except (LocalAdmissionClosedError, gpu_guard.GpuBudgetError) as exc:
            raise Busy(str(exc)) from None
        except ResidencyError as exc:
            raise Refused(409, str(exc), code="residency") from None
        except Exception as exc:  # noqa: BLE001 — admission must succeed or the call waits
            log.warning("coder-llm ensure_room failed model=%s", model, exc_info=True)
            raise Busy(f"model admission failed: {exc}") from None
        if admitted != model:
            raise Refused(
                409, f"the box now serves {admitted}, not this session's {model}", code="engine"
            )
        efforts = await engine_efforts(self._request)
        level = engine_level(efforts, JCODE_EXECUTOR_TASK, model)
        if level is not None:
            apply_level(payload, level)
        apply_replay(payload, efforts, model)
        strip_client_overrides(payload)
        tokenizer: Tokenizer | None = getattr(self._state, "coder_tokenizer", None)
        counted, images = _without_images(payload) if self._checked.images else (payload, 0)
        try:
            async with asyncio.timeout(TOKENIZE_TIMEOUT_S):
                if tokenizer is not None:
                    prompt_tokens = await tokenizer(model, counted)
                else:
                    prompt_tokens = await exact_prompt_tokens(gateway_url, model, counted)
        except httpx.HTTPStatusError as exc:
            # The engine refusing the count (4xx, or 501 for a route it lacks) refuses every
            # retry the same way: held as `busy`, the turn would wait forever.
            code = exc.response.status_code
            if 400 <= code < 500 or code == 501:
                raise Refused(
                    409, f"the model server would not count the prompt (HTTP {code})", code="count"
                ) from None
            raise Busy(f"could not count the prompt: HTTP {code}") from None
        except Exception as exc:  # noqa: BLE001 — never sized by the guess
            raise Busy(f"could not count the prompt: {type(exc).__name__}") from None
        prompt_tokens += images * local_catalog.VISION_MAX_IMAGE_TOKENS
        if not pins:
            try:
                admission = admit(
                    pool,
                    JCODE_ROLE,
                    prompt_tokens=prompt_tokens,
                    max_tokens=int(payload["max_tokens"]),
                )
            except SlotCapError as exc:
                raise Refused(
                    400,
                    str(context_length_exceeded(exc)["error"]["message"]),
                    code="context_length",
                ) from None
            payload["max_tokens"] = admission.max_tokens
            return await self._open(stack, payload, gateway_url, model)
        assert guard is not None  # checked above for a pinning engine
        # The slot map is the only placer (WARM_SLOT_POOL_PLAN): keyed by session, so a
        # session's next turn finds its own conversation slot warm.
        placer = getattr(self._state, "kv_prefix", None)
        if placer is None:
            raise Busy("the slot map is not wired")
        key = slot_key(self._session, small=self._checked.small, child=self._child)
        try:
            slot = await placer.place(model, JCODE_ROLE, key, wait_s=0)
        except KvPoolBusyError as exc:
            raise Busy(str(exc)) from None
        if slot is None:
            raise Busy("the jcode slot cannot be pinned right now")
        stack.push_async_callback(placer.release, model, slot)
        try:
            placement = await stack.enter_async_context(
                guard.placed(
                    model,
                    pool,
                    JCODE_ROLE,
                    slot=slot,
                    prompt_tokens=prompt_tokens,
                    max_tokens=int(payload["max_tokens"]),
                    wait_s=0,
                )
            )
        except SlotCapError as exc:
            raise Refused(
                400, str(context_length_exceeded(exc)["error"]["message"]), code="context_length"
            ) from None
        except KvPoolBusyError as exc:
            raise Busy(str(exc)) from None
        if placement.slot is None or placement.role != JCODE_ROLE:
            raise Busy("the jcode slot cannot be pinned right now")
        payload["id_slot"] = placement.slot
        payload["max_tokens"] = placement.max_tokens
        return await self._open(stack, payload, gateway_url, model)

    async def _open(
        self,
        stack: contextlib.AsyncExitStack,
        payload: dict[str, Any],
        gateway_url: str,
        model: str,
    ) -> httpx.Response:
        """Send the admitted request and track it as a Coder call."""
        factory = getattr(self._state, "jcode_llm_client_factory", None) or httpx.AsyncClient
        client = factory(base_url=gateway_url.rstrip("/"), timeout=_TIMEOUT)
        stack.push_async_callback(client.aclose)
        # Opened as the request goes out, not when headers come back: llama-server answers a
        # non-streamed call only once it is done, which would list the call as instant.
        self._call = await stack.enter_async_context(
            model_calls.track(
                model_calls.CODE,
                "coding",
                model=model,
                task=JCODE_EXECUTOR_TASK,
                kind="Coder",
                subject=self._session.repo,
                ref=f"coder:{self._session.sid}",
                purpose="Working on your request",
            )
        )
        await pin_audit.check(model, payload=payload)
        return await stack.enter_async_context(
            client.stream("POST", "/chat/completions", json=payload)
        )

    async def _relay(
        self, upstream: httpx.Response, queue: asyncio.Queue[_Head | bytes | None]
    ) -> None:
        status = getattr(upstream, "status_code", 200)
        usage: dict[str, Any] = {"completion": self._number, "small": self._checked.small}
        if self._child is not None:
            usage["child"] = self._child
        if status >= 400:
            if self._call is not None:
                self._call.failed(f"gateway HTTP {status}")
            body = b""
            async for chunk in upstream.aiter_raw():
                body += chunk
                if len(body) > _ERROR_CAP:
                    break
            if status == 503:
                self._session.stats.busy += 1
                queue.put_nowait(_error(503, "the model server is busy", "busy"))
            else:
                queue.put_nowait(_Head(status, "application/json", body[:_ERROR_CAP]))
            return
        # Charged now, as the model starts answering: a `busy` the gateway retries never
        # reaches here, and one the sandbox abandons mid-stream is charged all the same.
        runner = getattr(self._state, "coder_runner", None)
        if runner is not None:
            # A title call or a subagent child's runs beside the session's own steps.
            runner.count_completion(
                self._session.sid,
                small=self._checked.small or self._child is not None,
                compaction=self._checked.compaction,
            )
        tap = model_calls.Tap(self._call or model_calls.Call({}))
        async with contextlib.aclosing(model_calls.relayed(upstream, tap)) as chunks:
            await self._relay_ok(chunks, queue, usage)

    async def _relay_ok(
        self,
        chunks: AsyncIterator[bytes],
        queue: asyncio.Queue[_Head | bytes | None],
        usage: dict[str, Any],
    ) -> None:
        # `chunks` is the gateway's body through `model_calls.relayed`: metered and loop-watched
        # BEFORE the scrub, so the Box vitals row gets the engine's timings the sandbox never sees.
        if not self._checked.stream:
            body = b""
            async for chunk in chunks:
                body += chunk
                if len(body) > RESPONSE_CAP:
                    queue.put_nowait(_error(502, "upstream response too large", "too_large"))
                    return
            try:
                parsed = json.loads(body)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                scrub(parsed, usage)
                body = json.dumps(parsed, separators=(",", ":")).encode()
            self._record(usage)
            queue.put_nowait(_Head(200, "application/json", body))
            return
        queue.put_nowait(_Head(200, "text/event-stream"))
        pending = b""
        async for chunk in chunks:
            pending += chunk
            *lines, pending = pending.split(b"\n")
            out = b"".join(scrub_sse_line(line, usage) + b"\n" for line in lines)
            if not self._put(queue, out) or len(pending) > RESPONSE_CAP:
                break
        else:
            self._put(queue, scrub_sse_line(pending, usage) if pending else b"")
        self._record(usage)

    def _record(self, usage: dict[str, Any]) -> None:
        if len(self._session.stats.usage) < MAX_USAGE_ROWS:
            self._session.stats.usage.append(usage)
        runner = getattr(self._state, "coder_runner", None)
        if runner is not None:
            runner.on_usage(self._session.sid, usage)
