"""Slot pinning and caps for raw OpenAI-shape requests that bypass the router.

The proxies that forward a client's own chat-completions body to the gateway (the jcode
sandbox proxy, the external remote-coder proxy) cannot go through `LlmRouter`, so on a pooled
model they hold the body to its role's cap and have the slot map place it here instead
(FLASH_NEXT_ENGINE_PLAN §4a, WARM_SLOT_POOL_PLAN).
The client never chooses: any slot, parallel-choice or generation-length field it sent is
dropped first, or one request could land in jerv's slot or grow past its cap.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import math
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, Final

import structlog

from jbrain.llm import gufo_cache, local_catalog, slot_roles
from jbrain.llm.kv_pool_guard import DEFAULT_WAIT_S, KvPoolBusyError
from jbrain.llm.slot_roles import SlotCapError, SlotRole

if TYPE_CHECKING:
    from jbrain.llm.kv_pool_guard import KvPoolGuard
    from jbrain.llm.slot_map import SlotPlacer

log = structlog.get_logger()

# llama-server fields that choose a slot, bypass `max_tokens`, or ask for parallel choices
# (each choice multiplies what one request holds in the slot past the cap it is fitted to).
_CLIENT_OVERRIDES: Final = ("id_slot", "slot_id", "n_predict", "n", "n_cmpl")

# The budget filled in when a client names none. Charged in full against the pool by the
# guard, so the slot's whole remaining cap would reserve far more than a coding turn writes.
DEFAULT_OUTPUT_TOKENS: Final = 32_768


# Gufo sets speculation once for the whole server and refuses a request that tunes it.
_GUFO_SPECULATION_PREFIXES: Final = ("speculative", "draft", "n_draft")


def strip_client_overrides(payload: dict[str, Any]) -> None:
    for key in _CLIENT_OVERRIDES:
        payload.pop(key, None)
    if not local_catalog.pins_slots(str(payload.get("model", ""))):
        _shape_for_gufo(payload)


def _shape_for_gufo(payload: dict[str, Any]) -> None:
    """Drop what Gufo refuses outright: per-request speculation, and a top-level
    `reasoning_effort` beside the template's own (Gufo 400s when the two disagree, and the
    template's is the one the model reads). Keep the call off Gufo's disk tier."""
    for key in [k for k in payload if k.startswith(_GUFO_SPECULATION_PREFIXES)]:
        del payload[key]
    kwargs = payload.get("chat_template_kwargs")
    if isinstance(kwargs, dict) and "reasoning_effort" in kwargs:
        payload.pop("reasoning_effort", None)
    # A relayed client's conversation stays off Gufo's disk tier and out of its RAM cache, which
    # hold the keeper's primed prefixes and the owner's own chats (`gufo_cache`), and its session
    # is ranked by the box, not by the client; a client cannot ask otherwise.
    payload["cache_persist"] = False
    payload["cache_ram"] = False
    payload.pop("cache_sacrificial", None)
    # Progress carries how much of the prompt was already cached, which tells a client whether
    # a guessed prefix is one the box has read (GUFO_ENGINE_PLAN G3).
    payload.pop("return_progress", None)
    gufo_cache.owner_request(str(payload.get("model", "")))


def _text_chars(content: object) -> tuple[int, int]:
    """(characters, images) of one message's `content`: a string, or a list of parts."""
    if isinstance(content, str):
        return len(content), 0
    chars = images = 0
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "image_url":
            images += 1
        elif isinstance(part.get("text"), str):
            chars += len(part["text"])
    return chars, images


def prompt_chars(payload: dict[str, Any]) -> tuple[int, int]:
    """(characters, images) of an OpenAI body, counted the way `slot_roles.prompt_chars`
    counts the router's turns — content text, tool calls' names and arguments, tool schemas —
    so both feed `prefill`'s calibrated ratio the same kind of number. JSON punctuation and
    base64 image data are not text the model reads as tokens one for one, so neither counts;
    images are charged flat instead."""
    chars = images = 0
    messages = payload.get("messages")
    for message in messages if isinstance(messages, list) else []:
        if not isinstance(message, dict):
            continue
        text, pictures = _text_chars(message.get("content"))
        chars += text
        images += pictures
        # A client that sends its thinking back has it rendered by a preserving template.
        reasoning = message.get("reasoning_content")
        if isinstance(reasoning, str):
            chars += len(reasoning)
        for call in message.get("tool_calls") or []:
            function = call.get("function") if isinstance(call, dict) else None
            if isinstance(function, dict):
                chars += slot_roles.tool_call_chars(
                    str(function.get("name") or ""), function.get("arguments") or ""
                )
    tools = payload.get("tools")
    for tool in tools if isinstance(tools, list) else []:
        function = tool.get("function") if isinstance(tool, dict) else None
        if isinstance(function, dict):
            chars += slot_roles.tool_schema_chars(
                str(function.get("name") or ""),
                str(function.get("description") or ""),
                function.get("parameters") or {},
            )
    return chars, images


# The vision projector's tokens: one per 32 x 32 px block (a 320 x 240 camera frame reads as
# ~75), and a picture under the request's floor is scaled up, aspect kept, until it reaches it.
_PX_PER_TOKEN: Final = 32
# The picture's start and end markers, and the grid rounding up on each side.
_IMAGE_TOKEN_SLACK: Final = 4
_INLINE_PREFIX: Final = "base64,"
# The JPEG frame types the engine decodes (baseline, extended, progressive), and the rest.
_SOF: Final = frozenset({0xC0, 0xC1, 0xC2})
_UNREAD_SOF: Final = frozenset({0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})
# How much of a picture's base64 is decoded to find its size: a canvas JPEG's frame header is
# in its first few hundred bytes, and a 4 MB picture is not decoded whole to read it.
_HEAD_B64: Final = 64 * 1024


def _image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG's IHDR or a JPEG's frame header, read the way the engine's
    decoder (stb_image) reads it: fill bytes before a marker are skipped, and only the frame
    types it decodes count. Anything else is None, which charges flat."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        # Only an IHDR first: stb_image also takes Apple's CgBI chunk ahead of it.
        if data[12:16] != b"IHDR" or len(data) < 24:
            return None
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            return None
        while i < len(data) and data[i] == 0xFF:
            i += 1
        if i + 7 >= len(data):
            return None
        marker = data[i]
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            i += 1
            continue
        # A frame type stb_image refuses, or the scan before any frame: no size it would use.
        if marker in _UNREAD_SOF or marker == 0xDA:
            return None
        if marker in _SOF:
            return int.from_bytes(data[i + 6 : i + 8], "big"), int.from_bytes(
                data[i + 4 : i + 6], "big"
            )
        i += 1 + int.from_bytes(data[i + 1 : i + 3], "big")
    return None


def image_tokens(url: str, floor: int) -> int:
    """What one inline picture costs at a per-request floor (apply-llama-image-floor.sh), or the
    flat charge when its size cannot be read, so an unread picture never under-books. Only the
    start is decoded: a header past it reads as unread."""
    at = url.find(_INLINE_PREFIX)
    head = url[at + len(_INLINE_PREFIX) :][:_HEAD_B64] if at >= 0 else ""
    try:
        data = base64.b64decode(head[: len(head) // 4 * 4], validate=False)
    except (binascii.Error, ValueError):
        data = b""
    size = _image_size(data)
    if size is None or min(size) <= 0:
        return slot_roles.IMAGE_TOKENS_CHARGE
    w, h = size
    native = (w / _PX_PER_TOKEN) * (h / _PX_PER_TOKEN)
    scale = math.sqrt(floor / native) if native < floor else 1.0
    grid = math.ceil(w * scale / _PX_PER_TOKEN) * math.ceil(h * scale / _PX_PER_TOKEN)
    return min(slot_roles.IMAGE_TOKENS_CHARGE, grid + _IMAGE_TOKEN_SLACK)


def _image_urls(payload: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    messages = payload.get("messages")
    for message in messages if isinstance(messages, list) else []:
        content = message.get("content") if isinstance(message, dict) else None
        for part in content if isinstance(content, list) else []:
            if isinstance(part, dict) and part.get("type") == "image_url":
                image = part.get("image_url")
                url = image.get("url") if isinstance(image, dict) else image
                urls.append(url if isinstance(url, str) else "")
    return urls


def estimate_prompt_tokens(
    served: str, payload: dict[str, Any], *, image_floor: int | None = None
) -> int:
    """`image_floor` is the per-request picture floor the caller sets: its pictures are charged
    at their real size against it rather than flat (the creature sends a day's small looks, a
    few hundred tokens each, that the flat charge would book at 4096)."""
    chars, images = prompt_chars(payload)
    if image_floor is None or image_floor <= 0:
        return slot_roles.estimate_prompt_tokens(served, chars=chars, n_images=images)
    pictures = sum(image_tokens(url, image_floor) for url in _image_urls(payload))
    return slot_roles.estimate_prompt_tokens(served, chars=chars) + pictures


def _budget(value: object) -> int | None:
    """A client's output budget as a positive int: an int, an integral float, or a numeric
    string all occur in the wild. Anything else (null, a bool, junk) reads as none."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    elif isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return None
    return value if isinstance(value, int) and value > 0 else None


def _requested_output(payload: dict[str, Any]) -> int | None:
    for key in ("max_tokens", "max_completion_tokens"):
        value = _budget(payload.get(key))
        if value is not None:
            return value
    return None


def _set_budget(payload: dict[str, Any], tokens: int) -> None:
    """Write the fitted budget to every field a server might read. A `max_completion_tokens`
    the client sent stays only as the fitted value, never its own."""
    payload["max_tokens"] = tokens
    if "max_completion_tokens" in payload:
        payload["max_completion_tokens"] = tokens


def fit_openai_request(
    served: str, payload: dict[str, Any], role: SlotRole, *, image_floor: int | None = None
) -> int:
    """Strip the client's slot overrides, then hold a pooled model's request to `role`'s cap,
    rewriting its output budget in `payload`. Returns the prompt estimate for `pinned_request`
    (0 for a model without a pool). Raises `SlotCapError` when the prompt cannot fit."""
    strip_client_overrides(payload)
    pool = local_catalog.pool_of(served)
    if pool is None:
        return 0
    prompt_tokens = estimate_prompt_tokens(served, payload, image_floor=image_floor)
    asked = _requested_output(payload)
    cap = pool.cap(role)
    if asked is None:
        room = cap - prompt_tokens
        if room < slot_roles.MIN_CLAMPED_OUTPUT:
            raise SlotCapError(
                role, cap=cap, prompt_tokens=prompt_tokens, max_tokens=slot_roles.MIN_CLAMPED_OUTPUT
            )
        _set_budget(payload, min(room, DEFAULT_OUTPUT_TOKENS))
        return prompt_tokens
    admission = slot_roles.admit(pool, role, prompt_tokens=prompt_tokens, max_tokens=asked)
    _set_budget(payload, admission.max_tokens)
    return prompt_tokens


def context_length_exceeded(exc: SlotCapError) -> dict[str, Any]:
    """OpenAI's error body, so a client reports a context overflow (and can compact) rather than
    a broken gateway. Sizes only, never prompt text."""
    return {
        "error": {
            "message": str(exc),
            "type": "invalid_request_error",
            "code": "context_length_exceeded",
        }
    }


def pool_busy(exc: KvPoolBusyError) -> dict[str, Any]:
    """OpenAI's error body for a call the shared KV pool cannot hold yet: a server-side,
    retryable condition, not the client's fault."""
    return {"error": {"message": str(exc), "type": "server_error", "code": "kv_pool_busy"}}


def error_bytes(body: dict[str, Any], *, stream: bool) -> bytes:
    """An error for a relay whose 200 headers are already sent: on a stream, the one SSE
    `data:` frame OpenAI clients read as an error, then `[DONE]`; otherwise the bare JSON body.
    Either way the client sees why, instead of a cut stream or an empty 200."""
    data = json.dumps(body)
    return f"data: {data}\n\ndata: [DONE]\n\n".encode() if stream else data.encode()


@contextlib.asynccontextmanager
async def pinned_request(
    guard: KvPoolGuard | None,
    model: str,
    payload: dict[str, Any],
    prompt_tokens: int,
    role: SlotRole,
    *,
    placer: SlotPlacer | None = None,
    key: str | None = None,
) -> AsyncIterator[int | None]:
    """Place a fitted request in a slot (the slot map, through `placer`: the api's disk store)
    and pin it there for as long as the caller streams it, yielding the slot; unpinned it lands
    wherever llama-server picks and may evict a warm prefix. A no-op off a pool, and unpinned
    with no placer or one that fails. Every slot busy past the wait raises `KvPoolBusyError`."""
    pool = local_catalog.slot_pool_of(model)
    if pool is None:
        yield None
        return
    slot: int | None = None
    if placer is not None:
        try:
            slot = await placer.place(model, role, key, wait_s=DEFAULT_WAIT_S)
        except KvPoolBusyError:
            raise
        except Exception:  # noqa: BLE001 — placement is a cache choice, never a failed call
            log.warning("llm.slot_place_failed", model=model, exc_info=True)
    try:
        if guard is None:
            if slot is not None:
                payload["id_slot"] = slot
            yield slot
            return
        async with guard.placed(
            model,
            pool,
            role,
            slot=slot,
            prompt_tokens=prompt_tokens,
            max_tokens=int(payload.get("max_tokens") or 0),
        ) as placement:
            _set_budget(payload, placement.max_tokens)
            if placement.slot is not None:
                payload["id_slot"] = placement.slot
            yield placement.slot
    finally:
        if placer is not None and slot is not None:
            with contextlib.suppress(Exception):
                await placer.release(model, slot)
