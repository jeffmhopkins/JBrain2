"""External LLM sessions: a token-gated public proxy to the on-box coder.

The owner mints an external session (owner-gated CRUD here) and hands its URL +
secret to a remote coder. An OpenAI-compatible client (grok build, etc.) points
OPENAI_BASE_URL at ``/api/ext/llm/<id>/v1`` (the client then hits
``/v1/chat/completions``) with its auth token set to the secret. The public
proxy (no owner gate — the bearer IS the credential) authenticates the secret,
refuses when the session is toggled off or the coder isn't resident on the box,
pins every request to the on-box coder, forwards straight to the local-llm
gateway's OpenAI endpoint, and meters the token usage back onto the session so
the owner's screen shows consumption.

The credential reuses the capability-token machinery (a `principals` row, kind
``external_llm``; the on/off toggle is the suspend flag). The model is the
configured coder (settings.jcode_model) — pinned, never the caller's choice.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from jbrain import model_calls, public_base
from jbrain.api.deps import AuthRepoDep, OwnerDep, SettingsDep
from jbrain.auth import service
from jbrain.config import JCODE_DEFAULT_MODEL, Settings
from jbrain.llm import local_catalog, repetition
from jbrain.llm.kv_pool_guard import KvPoolBusyError
from jbrain.llm.openai_slot_fit import (
    context_length_exceeded,
    error_bytes,
    fit_openai_request,
    pinned_request,
    pool_busy,
)
from jbrain.llm.slot_roles import JCODE_ROLE, SlotCapError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

log = logging.getLogger(__name__)

router = APIRouter()

# Principal ids are UUIDs; validate the shape so a caller-supplied id can't carry a
# `/` or `..` anywhere it's interpolated.
_ID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


class MintRequest(BaseModel):
    label: str = Field(default="external session", min_length=1, max_length=128)
    # Optional time-box (hours). None / 0 = no expiry — an external endpoint is long-lived
    # and controlled via the on/off toggle and revoke instead.
    ttl_hours: float | None = Field(default=None, ge=0.25, le=24 * 365)


class MintOut(BaseModel):
    id: str
    label: str
    expires_at: str | None
    # The bearer secret + the base URL the remote client uses (append ``/v1`` for
    # OPENAI_BASE_URL). Shown EXACTLY once — never recoverable from the list.
    token: str
    url: str


class ExternalOut(BaseModel):
    id: str
    label: str
    enabled: bool
    created_at: str
    expires_at: str | None
    last_used_at: str | None
    in_tokens: int
    out_tokens: int
    requests: int


class EnabledRequest(BaseModel):
    enabled: bool


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


async def _public_base(request: Request, settings: Settings) -> str:
    """The internet-reachable base the remote client points at: the configured public
    base URL, else the origin this request arrived on (LAN/dev)."""
    configured = await public_base.for_request(request, settings)
    return configured or str(request.base_url).rstrip("/")


@router.post("/jcode/external", status_code=201)
async def mint_external(
    body: MintRequest, request: Request, _owner: OwnerDep, repo: AuthRepoDep, settings: SettingsDep
) -> MintOut:
    """Mint an external-LLM session (owner only). Returns the secret + endpoint URL once."""
    key, record = await service.mint_external_llm(repo, body.label, body.ttl_hours)
    return MintOut(
        id=record.id,
        label=record.label,
        expires_at=_iso(record.expires_at),
        token=key,
        url=f"{await _public_base(request, settings)}/api/ext/llm/{record.id}",
    )


@router.get("/jcode/external")
async def list_external(_owner: OwnerDep, repo: AuthRepoDep) -> list[ExternalOut]:
    """The live (non-revoked) external sessions with cumulative usage (owner only)."""
    return [
        ExternalOut(
            id=s.id,
            label=s.label,
            enabled=s.enabled,
            created_at=_iso(s.created_at) or "",
            expires_at=_iso(s.expires_at),
            last_used_at=_iso(s.last_used_at),
            in_tokens=s.in_tokens,
            out_tokens=s.out_tokens,
            requests=s.requests,
        )
        for s in await repo.list_external_llm()
    ]


@router.post("/jcode/external/{sid}/enabled")
async def set_enabled(
    sid: str, body: EnabledRequest, _owner: OwnerDep, repo: AuthRepoDep
) -> dict[str, bool]:
    """Flip the on/off toggle (owner only). 404 on an unknown / revoked id."""
    if not _ID_RE.match(sid) or not await repo.set_external_llm_enabled(sid, body.enabled):
        raise HTTPException(status_code=404, detail="unknown external session")
    return {"enabled": body.enabled}


@router.delete("/jcode/external/{sid}", status_code=204)
async def revoke_external(sid: str, _owner: OwnerDep, repo: AuthRepoDep) -> None:
    """Revoke (delete) an external session (owner only). 404 on unknown / already-gone."""
    if not _ID_RE.match(sid) or not await repo.revoke_external_llm(sid):
        raise HTTPException(status_code=404, detail="unknown external session")


# --- The public, token-gated proxy (NO owner gate — the bearer is the credential) ---


def _coder(settings: object) -> str:
    """The configured coder's catalog id; a box `.env` still naming a retired model gets the
    shipped default, not a 503 on every call for a model that can never load."""
    return local_catalog.live_pick(getattr(settings, "jcode_model", "")) or JCODE_DEFAULT_MODEL


def _served_model(model_id: str) -> str:
    """The gateway's served-model name for a catalog id (they match for the coder, but
    resolve via the catalog to be correct)."""
    m = local_catalog.get(model_id)
    return m.served_model if m else model_id


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    # OpenAI-compatible clients send the secret as a Bearer token (OPENAI_API_KEY); also
    # accept x-api-key.
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.headers.get("x-api-key", "").strip()


def _tokens(usage: dict) -> tuple[int, int]:
    """(input, output) from an OpenAI usage object (``prompt_tokens``/``completion_tokens``)."""
    in_tok = int(usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or 0)
    return in_tok, out_tok


def _usage_from_chunks(chunks: list[bytes]) -> tuple[int, int]:
    """Best-effort (input, output) token counts from a buffered OpenAI response —
    streaming (SSE) or whole JSON. Returns (0, 0) when usage can't be parsed; metering
    must never break the proxy."""
    in_tok = out_tok = 0
    try:
        body = b"".join(chunks)
        # Non-streaming: a single JSON object with a top-level `usage`.
        try:
            obj = json.loads(body)
            usage = obj.get("usage") if isinstance(obj, dict) else None
            if isinstance(usage, dict):
                return _tokens(usage)
        except (json.JSONDecodeError, ValueError):
            pass
        # Streaming: OpenAI carries the full usage on the final chunk (with
        # stream_options.include_usage). Take the max across every `data:` line.
        for raw in body.split(b"\n"):
            line = raw.strip()
            if not line.startswith(b"data:"):
                continue
            try:
                evt = json.loads(line[5:].strip())
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(evt, dict) and isinstance(evt.get("usage"), dict):
                i, o = _tokens(evt["usage"])
                in_tok, out_tok = max(in_tok, i), max(out_tok, o)
    except Exception:  # noqa: BLE001 - metering is best-effort, never fatal
        log.debug("external-llm usage parse failed", exc_info=True)
    return in_tok, out_tok


async def _proxy(request: Request, sid: str, upstream_path: str, *, meter: bool) -> Response:
    settings = request.app.state.settings
    repo = request.app.state.auth_repo
    if not _ID_RE.match(sid):
        raise HTTPException(status_code=404, detail="unknown external session")
    # 1. Authenticate the bearer secret. None covers unknown / revoked / OFF / expired.
    principal = await service.authenticate_external_llm(repo, _bearer(request))
    if principal is None or principal.id != sid:
        raise HTTPException(status_code=401, detail="invalid or disabled external session")

    # 2. The coder must be resident — never trigger an on-demand load for a remote caller.
    served = _served_model(_coder(settings))
    gateway = getattr(request.app.state, "local_gateway", None)
    gateway_url = getattr(settings, "local_llm_url", "") or ""
    if gateway is None or not gateway_url:
        raise HTTPException(status_code=503, detail="on-box LLM is not configured")
    try:
        resident = await gateway.running()
    except Exception:  # noqa: BLE001 - a gateway hiccup reads as "not loaded"
        resident = set()
    if served not in resident:
        raise HTTPException(status_code=503, detail="the coder model is not loaded")

    # 3. Pin the model and forward straight to the gateway's OpenAI endpoint, streaming the
    #    response back verbatim while teeing it for usage metering. The gateway is
    #    unauthenticated on the internal network — no upstream credential.
    try:
        payload = json.loads(await request.body() or b"{}")
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid JSON body") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be a JSON object")
    payload["model"] = served  # pin to the on-box coder; ignore the caller's choice
    # A remote coder is jcode traffic: on a pooled model it is held to the jcode slot's cap and
    # pinned to that slot through the shared pool guard, exactly as the jcode proxy is. The
    # client's slot, parallel-choice and output-length fields are dropped by the fit itself.
    try:
        prompt_tokens = fit_openai_request(served, payload, JCODE_ROLE)
    except SlotCapError as exc:
        return JSONResponse(status_code=400, content=context_length_exceeded(exc))
    pool_guard = getattr(request.app.state, "kv_pool_guard", None)
    client = httpx.AsyncClient(base_url=gateway_url.rstrip("/"), timeout=httpx.Timeout(600.0))

    captured: list[bytes] = []
    stream = bool(payload.get("stream"))

    async def relay() -> AsyncIterator[bytes]:
        # The guard's wait runs inside the body, after the 200 headers: placing before them
        # would hold a pending placement for a response that may never be iterated. So a busy
        # pool is written into the body as an OpenAI error rather than cutting the stream.
        tap: model_calls.Tap | None = None
        try:
            async with (
                pinned_request(
                    pool_guard,
                    served,
                    payload,
                    prompt_tokens,
                    JCODE_ROLE,
                    placer=getattr(request.app.state, "kv_prefix", None),
                ),
                model_calls.track(
                    model_calls.EXTERNAL,
                    "external coder",
                    model=served,
                    kind="External coder",
                    ref=f"external:{sid}" if sid else "",
                    purpose="Answering an external coding agent",
                ) as call,
                client.stream("POST", upstream_path, json=payload) as upstream,
            ):
                if getattr(upstream, "status_code", 200) >= 400:
                    call.failed(f"gateway HTTP {upstream.status_code}")
                tap = model_calls.Tap(call)
                async with contextlib.aclosing(model_calls.relayed(upstream, tap)) as chunks:
                    async for chunk in chunks:
                        if meter:
                            captured.append(chunk)
                        yield chunk
        except KvPoolBusyError as exc:
            log.warning("external-llm request deferred, KV pool busy sid=%s: %s", sid, exc)
            yield error_bytes(pool_busy(exc), stream=stream)
        except SlotCapError as exc:
            yield error_bytes(context_length_exceeded(exc), stream=stream)
        finally:
            await client.aclose()
            if meter:
                in_tok, out_tok = _usage_from_chunks(captured)
                if not (in_tok or out_tok) and tap is not None and tap.looping:
                    # Cut on a loop before the gateway's usage chunk: ~4 characters a token for
                    # what it wrote, and the prompt as fitted (or ~4 characters a token too), so
                    # the burn is still billed.
                    fitted = prompt_tokens or repetition.prompt_chars(payload) // 4
                    in_tok, out_tok = fitted, tap.written_chars // 4
                if in_tok or out_tok:
                    try:
                        await service.record_external_usage(repo, sid, in_tok, out_tok)
                    except Exception:  # noqa: BLE001 - metering must not fail the call
                        log.warning("external-llm usage record failed sid=%s", sid, exc_info=True)

    media = "text/event-stream" if stream else "application/json"
    return StreamingResponse(relay(), media_type=media)


@router.post("/ext/llm/{sid}/v1/chat/completions")
async def proxy_chat_completions(sid: str, request: Request) -> Response:
    """Proxy an OpenAI Chat Completions call to the on-box coder (token-gated, metered).

    Lets an OpenAI-compatible client (grok build, etc.) target the on-box coder — the
    bearer secret authenticates, the model is pinned, and token usage is metered back."""
    return await _proxy(request, sid, "/chat/completions", meter=True)


@router.get("/ext/llm/{sid}/v1/models")
async def proxy_models(sid: str, request: Request) -> dict[str, object]:
    """List the served model (token-gated, not metered). OpenAI clients hit this to
    discover/validate the model before a completion; we advertise only the pinned on-box
    coder, since that's all the proxy will ever run."""
    settings = request.app.state.settings
    repo = request.app.state.auth_repo
    if not _ID_RE.match(sid):
        raise HTTPException(status_code=404, detail="unknown external session")
    principal = await service.authenticate_external_llm(repo, _bearer(request))
    if principal is None or principal.id != sid:
        raise HTTPException(status_code=401, detail="invalid or disabled external session")
    served = _served_model(_coder(settings))
    return {
        "object": "list",
        "data": [{"id": served, "object": "model", "created": 0, "owned_by": "jbrain"}],
    }
