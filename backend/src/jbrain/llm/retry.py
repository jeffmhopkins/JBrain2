"""Shared HTTP POST with bounded retries and exponential backoff.

Retries cover 429, 5xx, and network errors only — auth failures and other
4xx are deterministic, so retrying them just burns rate limit. Error logs
carry status and provider, never request or response bodies: prompts contain
private notes.
"""

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import structlog

from jbrain.llm.errors import (
    LlmAuthError,
    LlmBadResponseError,
    LlmContextOverflowError,
    LlmRateLimitError,
    LlmStreamInterruptedError,
    LlmTransientError,
)

log = structlog.get_logger()

MAX_TRIES = 4
BASE_DELAY_SECONDS = 0.5
_NOT_FOUND_CHARS = 200


def _looks_like_context_overflow(body_text: str) -> bool:
    """Whether a rejected request's body says the prompt outgrew the context window.
    llama.cpp/llama-swap answers 400 with "the request exceeds the available context
    size ... n_ctx = ...". Matched on SPECIFIC context-length phrases (wording shifts a
    little across builds) — deliberately NOT a loose "context" + "too long" heuristic,
    which misfires on unrelated 400s (a tool-arg validation error naming a `context`
    field, say). Only the CLASSIFICATION reads the body — the raised error carries none
    of it (bodies can echo the private prompt)."""
    t = body_text.lower()
    return any(
        needle in t
        for needle in (
            "n_ctx",
            "context size",
            "context window",
            "context length",
            "exceeds the available context",
            "exceed the context",
            "exceeds the context",
        )
    )


def _rejected(
    provider: str, status_code: int, url: str, payload: dict[str, Any], said: str
) -> None:
    # A terminal 4xx used to leave nothing in the log but the error string; this is the call's
    # shape, never its content, so the next one can be traced on the box (owner, 2026-12-07).
    log.warning(
        "llm.rejected",
        provider=provider,
        status=status_code,
        path=httpx.URL(url).path,
        model=str(payload.get("model", "")),
        slot=payload.get("id_slot"),
        messages=len(payload.get("messages") or ()),
        tools=len(payload.get("tools") or ()),
        stream=bool(payload.get("stream")),
        said=said,
    )


def _terminal_4xx(
    provider: str, status_code: int, body_text: str, url: str, payload: dict[str, Any]
) -> LlmBadResponseError:
    """The exception for a non-retryable 4xx: a context-overflow subtype when a LOCAL
    model's body says the prompt exceeded its window (so the UI can tell the owner to
    raise the on-box window — advice that only applies to a local model), else a plain
    bad-response. A cloud overflow stays a generic bad-response: "raise the window in
    Settings" is meaningless for a hosted model. Neither carries the body — just the
    status and provider — except a local 404's, which names what was missing."""
    said = ""
    if provider == "local" and status_code == 404:
        said = " ".join(body_text.split())[:_NOT_FOUND_CHARS]
    # The log must never change the error the caller sees, whatever the payload's shape.
    with contextlib.suppress(Exception):
        _rejected(provider, status_code, url, payload, said)
    if provider == "local" and _looks_like_context_overflow(body_text):
        return LlmContextOverflowError(f"{provider}: context window exceeded")
    if provider == "local" and status_code == 404:
        # llama-swap's and llama-server's 404s name what they could not find (a model, a
        # route) and carry no request content; capped anyway, since the base URL could point
        # through some other proxy. Without it a failed drill read only "HTTP 404" (2026-12-07).
        return LlmBadResponseError(f"{provider}: HTTP 404{': ' + said if said else ''}")
    return LlmBadResponseError(f"{provider}: HTTP {status_code}")


async def post_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    provider: str,
    # Not an asyncio deadline — the httpx per-request timeout (ASYNC109-safe name).
    request_timeout: float,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> dict[str, Any]:
    """POST and return the parsed JSON body, retrying retryable failures."""
    last_error: Exception = LlmTransientError(f"{provider}: no attempt made")
    for attempt in range(MAX_TRIES):
        if attempt:
            await sleep(BASE_DELAY_SECONDS * 2 ** (attempt - 1))
        try:
            async with httpx.AsyncClient(timeout=request_timeout, transport=transport) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            last_error = LlmTransientError(f"{provider}: network error: {type(exc).__name__}")
            log.warning("llm.retry", provider=provider, reason="network", attempt=attempt + 1)
            continue
        if resp.status_code == 200:
            try:
                body: dict[str, Any] = resp.json()
            except json.JSONDecodeError as exc:
                raise LlmBadResponseError(f"{provider}: 200 with non-JSON body") from exc
            return body
        if resp.status_code in (401, 403):
            raise LlmAuthError(f"{provider}: HTTP {resp.status_code}")
        if resp.status_code == 429:
            last_error = LlmRateLimitError(f"{provider}: HTTP 429")
        elif resp.status_code >= 500:
            last_error = LlmTransientError(f"{provider}: HTTP {resp.status_code}")
        else:
            raise _terminal_4xx(provider, resp.status_code, resp.text, url, payload)
        log.warning("llm.retry", provider=provider, status=resp.status_code, attempt=attempt + 1)
    raise last_error


async def _iter_sse_data(resp: httpx.Response, provider: str) -> AsyncIterator[dict[str, Any]]:
    """Yield the parsed JSON of each SSE `data:` line. `[DONE]` ends the stream
    (OpenAI's sentinel); Anthropic carries the same shape on every event's data,
    so the event: line is ignored and the payload's own `type` is the switch."""
    async for line in resp.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if not data or data == "[DONE]":
            if data == "[DONE]":
                return
            continue
        try:
            yield json.loads(data)
        except json.JSONDecodeError as exc:
            raise LlmBadResponseError(f"{provider}: malformed SSE data line") from exc


async def stream_sse(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    provider: str,
    request_timeout: float,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AsyncGenerator[dict[str, Any]]:
    """POST a streaming request and yield each parsed SSE event.

    Retries the same failures `post_json` does — but only *until the response is
    accepted* (a 200). Once accepted, the generation has begun server-side, so a
    drop while reading the body fails hard rather than replaying: retrying would
    re-bill a non-idempotent generation, and SSE has no resume. Same body-free
    error logs (prompts are private)."""
    last_error: Exception = LlmTransientError(f"{provider}: no attempt made")
    for attempt in range(MAX_TRIES):
        if attempt:
            await sleep(BASE_DELAY_SECONDS * 2 ** (attempt - 1))
        committed = False
        try:
            # The stream depends on the client, so these can't collapse to one
            # `with` (SIM117) — the second context references the first's value.
            async with httpx.AsyncClient(  # noqa: SIM117
                timeout=request_timeout, transport=transport
            ) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code != 200:
                        await resp.aread()
                        if resp.status_code in (401, 403):
                            raise LlmAuthError(f"{provider}: HTTP {resp.status_code}")
                        if resp.status_code == 429:
                            last_error = LlmRateLimitError(f"{provider}: HTTP 429")
                        elif resp.status_code >= 500:
                            last_error = LlmTransientError(f"{provider}: HTTP {resp.status_code}")
                        else:
                            # Body already pulled by aread() above; classify (context
                            # overflow vs generic) without logging it.
                            raise _terminal_4xx(provider, resp.status_code, resp.text, url, payload)
                        log.warning(
                            "llm.retry",
                            provider=provider,
                            status=resp.status_code,
                            attempt=attempt + 1,
                        )
                        continue
                    # 200: the request is accepted and the model is generating —
                    # no failure past here may retry (it would re-bill a turn).
                    committed = True
                    async for event in _iter_sse_data(resp, provider):
                        yield event
                    return
        except httpx.HTTPError as exc:
            if committed:
                raise LlmStreamInterruptedError(
                    f"{provider}: stream interrupted: {type(exc).__name__}"
                ) from exc
            last_error = LlmTransientError(f"{provider}: network error: {type(exc).__name__}")
            log.warning("llm.retry", provider=provider, reason="network", attempt=attempt + 1)
            continue
    raise last_error
