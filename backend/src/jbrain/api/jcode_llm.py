"""Residency-aware, multi-model proxy for the jcode sandbox's grok CLI (live `/model`).

The sandbox's grok CLI lists every installed tool-capable local model and lets the owner
switch between them live with `/model` — plan on the reasoner (gpt-oss-120b), execute on
the coder (qwen3-coder-next). On a single unified-memory box two large models can't
co-reside, and the gateway is a `swap: false` group that never evicts on its own, so a
switch would otherwise STACK both and drive the box into a reclaim-livelock freeze. This
proxy runs the residency evictor (jbrain.llm.residency.ensure_room) before forwarding each
completion, so a switch frees the fewest resident models to hold the free-RAM floor and
the gateway's on-demand load of the switched-to model fits — a safe cold swap.

Every completion is serialized through a single per-box swap lock (app.state), so only ONE
model is ever loading/serving at a time: a request for a DIFFERENT model waits for the
in-flight one to finish, then cold-swaps. That is what makes parallel agents / concurrent
turns safe — without it two requests would each evict the other's model and load both at
once, the exact thrash we're avoiding.

Internal-only: reachable from the jcode sandbox over the `jcode` docker network, Bearer-
authed with the shared jcode gateway token (the sandbox already holds it — compose passes
it as GROK_API_KEY). Contrast `external_llm`, a metered proxy for a REMOTE coder that PINS
the model and refuses an unloaded one; here we honour the caller's choice and trigger the
load — that is the whole point.

While a non-Standard engine (Flash-Next) serves, both of code mode's roles run on its one model
and carry the owner's Flash-Next level for that role (`_engine_level`): the executor is grok's
default model, the planner its `plan` subagent, told apart by the model name grok sends.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from jbrain import model_calls, queue
from jbrain.auth.keys import secrets_equal
from jbrain.config import JCODE_DEFAULT_MODEL
from jbrain.ingest.imageprep import pdf_page_images
from jbrain.llm import engine as engines
from jbrain.llm import gpu_guard, local_catalog
from jbrain.llm.engine_effort import EngineEfforts
from jbrain.llm.kv_pool_guard import KvPoolBusyError
from jbrain.llm.openai_compat import apply_local_reasoning
from jbrain.llm.openai_slot_fit import (
    context_length_exceeded,
    error_bytes,
    fit_openai_request,
    pinned_request,
    pool_busy,
)
from jbrain.llm.residency import ResidencyError
from jbrain.llm.router import CODE_TIER, JCODE_EXECUTOR_TASK, JCODE_PLANNER_TASK
from jbrain.llm.slot_roles import JCODE_ROLE, SlotCapError
from jbrain.settings_store import JCODE_PLANNER_SAME
from jbrain.vision import OcrServiceError
from jbrain.web.fetch import JS_SHELL_MESSAGE, JS_SHELL_NOTE, WebFetchError
from jbrain.web.search import WebSearchError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

log = logging.getLogger(__name__)

router = APIRouter()

# Long completions: a live `/model` switch cold-loads the model, adding tens of seconds
# before the first token, so the upstream read must not time out under it.
_TIMEOUT = httpx.Timeout(600.0)


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.headers.get("x-api-key", "").strip()


def _authorize(request: Request) -> None:
    """Fail-closed shared-token auth: the caller must present the jcode gateway secret.
    An empty configured token (code mode not provisioned) refuses every call."""
    token = getattr(request.app.state.settings, "jcode_gateway_token", "") or ""
    if not token or not secrets_equal(_bearer(request), token):
        raise HTTPException(status_code=401, detail="unauthorized")


async def _engine(request: Request) -> engines.Engine:
    active = getattr(request.app.state, "active_engine", None)
    return await active.get() if active is not None else engines.DEFAULT_ENGINE


async def _models(request: Request) -> tuple[local_catalog.LocalModel, ...]:
    """The jcode-capable models of the ACTIVE engine, read per request (TTL-cached on
    app.state). A list fixed to the standard engine would offer gpt-oss after a switch to
    Flash-Next, and residency then refuses every completion for it."""
    settings = request.app.state.settings
    return local_catalog.jcode_models(
        getattr(settings, "local_llm_enabled", False),
        getattr(settings, "local_models", []),
        await _engine(request),
    )


async def _served_on_engine(
    request: Request, requested: str, models: tuple[local_catalog.LocalModel, ...]
) -> str:
    """The model a sandbox request actually runs on (FLASH_NEXT_ENGINE_PLAN §4c).

    The sandbox's grok config was rendered for whichever engine served when the session
    started, so after a switch it keeps naming the other engine's model. While Flash-Next
    serves, any of those names runs on Flash-Next; while Standard serves, a Flash-Next name
    falls back to the configured jcode model (else the first offered one) — never a 400 for a
    model the owner picked in good faith. A retired model's name is such a pick too: the box's
    `.env` and stored settings outlive the catalog cut that dropped it. Any other name outside
    the catalog is returned unchanged and refused by the allow-list."""
    offered = {m.served_model for m in models}
    retired = requested in local_catalog.RETIRED_IDS
    if requested in offered or (local_catalog.get_by_served(requested) is None and not retired):
        return requested
    mapped = local_catalog.remap_for_engine(requested, await _engine(request))
    if mapped is not None and not (retired and mapped == requested):
        return mapped
    settings = request.app.state.settings
    store = getattr(request.app.state, "settings_store", None)
    configured = ""
    if store is not None:
        with contextlib.suppress(Exception):
            configured = await store.jcode_model(queue.SYSTEM_CTX)
    configured = local_catalog.live_pick(configured, getattr(settings, "jcode_model", ""))
    picked = local_catalog.get(configured)
    if picked is not None and picked.served_model in offered:
        return picked.served_model
    return models[0].served_model if models else requested


def _served(model_id: str) -> str:
    model = local_catalog.get(model_id)
    return model.served_model if model is not None else model_id


async def _role_task(request: Request, requested: str) -> str:
    """The engine-effort task a request is for: `jcode.planner` when grok named the owner's
    planner, else `jcode.executor`.

    grok sends only the model of the block it picked — the default (the executor) or the one
    pinned to its `plan` subagent — so the name, BEFORE any remap, is the role. The picks are
    the owner's current ones (a session fixes its own at create, so one changed since reads as
    the executor). Single-model ("same", or the same model in both picks) has no separate
    planner request: everything is the executor."""
    settings = request.app.state.settings
    store = getattr(request.app.state, "settings_store", None)
    executor = planner = ""
    if store is not None:
        with contextlib.suppress(Exception):
            executor = await store.jcode_model(queue.SYSTEM_CTX)
            planner = await store.jcode_planner_model(queue.SYSTEM_CTX)
    if planner == JCODE_PLANNER_SAME:
        return JCODE_EXECUTOR_TASK
    # Resolved as the session was (jcode._resolve_*): a retired pick falls through.
    executor = local_catalog.live_pick(executor, getattr(settings, "jcode_model", ""))
    planner = local_catalog.live_pick(planner, getattr(settings, "jcode_planner_model", ""))
    executor_served = _served(executor or JCODE_DEFAULT_MODEL)
    planner_served = _served(planner)
    if planner_served and requested == planner_served and planner_served != executor_served:
        return JCODE_PLANNER_TASK
    return JCODE_EXECUTOR_TASK


async def _engine_efforts(request: Request) -> EngineEfforts | None:
    """The owner's per-engine levels (the router's own TTL cache), or None when unwired."""
    cache = getattr(request.app.state, "engine_efforts", None)
    if cache is None:
        return None
    try:
        return await cache.get()
    except Exception:  # noqa: BLE001 — a settings hiccup keeps grok's own level
        return None


def _engine_level(efforts: EngineEfforts | None, task: str, served: str) -> str | None:
    """The owner's level for `task` on the engine `served` runs on — the role's row, else the
    "code" tier's — or None: a Standard model, or no row, and the request goes as grok sent it."""
    engine = local_catalog.engine_of(served)
    if efforts is None or engine == engines.STANDARD:
        return None
    level, _scope = efforts.resolve(engine, task, CODE_TIER)
    return level


def _apply_level(payload: dict[str, Any], level: str) -> None:
    """Put the owner's level on the request in place of any grok sent, encoded the way the
    adapter encodes a local call's (`apply_local_reasoning`). The owner's level wins: it was
    set for this engine's model, where grok's is a level it sends every model it talks to —
    so every reasoning field the client may have set is cleared first, or a leftover would
    contradict the one applied."""
    payload.pop("reasoning_effort", None)
    payload.pop("reasoning", None)
    kwargs = payload.get("chat_template_kwargs")
    if isinstance(kwargs, dict):
        kwargs.pop("enable_thinking", None)
        kwargs.pop("reasoning_effort", None)
        if not kwargs:
            payload.pop("chat_template_kwargs")
    elif kwargs is not None:
        payload.pop("chat_template_kwargs")
    apply_local_reasoning(payload, level)


# Short, unique `/model` handles for the sandbox's grok CLI, keyed by served name. grok's
# config block key — what `/model`, `[models] default`, and `[subagents.models]` reference —
# becomes the alias; the block's `model =` stays the real served name the proxy validates
# and forwards. A served name with no entry keeps itself as the handle (no collision).
_ALIASES: dict[str, str] = {
    "qwen3.5-0.8b": "qwen-tiny",
    "qwen3.5-4b": "qwen-4b",
}


def _alias(served: str) -> str:
    return _ALIASES.get(served, served)


def _window(model: local_catalog.LocalModel) -> int:
    # On a pooled model grok must budget against the jcode slot's cap, not the model's window:
    # past the cap the proxy refuses the request.
    return model.kv_pool.cap(JCODE_ROLE) if model.kv_pool is not None else model.context_window


async def _standard_handles(request: Request) -> str:
    """While an engine with a sole model serves, a block per installed Standard coder that runs
    on that model, so the grok config keeps the session's executor and planner names.

    A session's executor and planner are Standard served names (fixed at create). Without
    their blocks a config rendered under Flash-Next has no block for its default and drops the
    `plan` pin — and with one name for both roles, the proxy cannot tell a planner request
    from an executor one to give each its own level. Each block names the sole model and its
    window; the proxy remaps the request onto it (`_served_on_engine`)."""
    sole = local_catalog.sole_model(await _engine(request))
    if sole is None:
        return ""
    settings = request.app.state.settings
    standard = local_catalog.jcode_models(
        getattr(settings, "local_llm_enabled", False),
        getattr(settings, "local_models", []),
        engines.STANDARD,
    )
    return "".join(
        f"{_alias(m.served_model)}|{m.served_model}|{sole.label}|{_window(sole)}\n"
        for m in standard
    )


@router.get("/jcode/llm/v1/models")
async def list_models(request: Request) -> Response:
    """The installed tool-capable models the sandbox offers via grok's `/model`.

    Default: OpenAI `{"object":"list","data":[…]}` (grok and other clients probe this) —
    `id` is the real served name. With `?format=lines`, an `alias|served|label|context_window`
    text block grok-config.sh renders into one `[model."alias"]` entry each (short `/model`
    handles, real served name in `model =`) — no JSON parsing in the shell."""
    _authorize(request)
    models = await _models(request)
    if request.query_params.get("format") == "lines":
        body = "".join(
            f"{_alias(m.served_model)}|{m.served_model}|{m.label}|{_window(m)}\n" for m in models
        )
        return Response(content=body + await _standard_handles(request), media_type="text/plain")
    data = [
        {"id": m.served_model, "object": "model", "created": 0, "owned_by": "jbrain"}
        for m in models
    ]
    return Response(
        content=json.dumps({"object": "list", "data": data}),
        media_type="application/json",
    )


@router.post("/jcode/llm/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    """Forward an OpenAI chat completion to the on-box gateway for the caller's CHOSEN
    model, first making room for it (evict-to-budget) so a live `/model` switch cold-swaps
    safely. 400 for a model outside the installed tool-capable set — a bad name must never
    drive an eviction."""
    _authorize(request)
    gateway_url = getattr(request.app.state.settings, "local_llm_url", "") or ""
    if not gateway_url:
        raise HTTPException(status_code=503, detail="on-box LLM is not configured")

    try:
        payload = json.loads(await request.body() or b"{}")
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid JSON body") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be a JSON object")

    models = await _models(request)
    requested = str(payload.get("model") or "")
    served = await _served_on_engine(request, requested, models)
    if served not in {m.served_model for m in models}:
        raise HTTPException(status_code=400, detail=f"unknown or unavailable model: {served!r}")
    payload["model"] = served
    # Read only when a non-Standard model is in play, so a Standard request costs nothing new
    # and is forwarded exactly as before.
    efforts: EngineEfforts | None = None
    task = JCODE_EXECUTOR_TASK
    if local_catalog.engine_of(served) != engines.STANDARD:
        efforts = await _engine_efforts(request)
        task = await _role_task(request, requested)
    # Before the swap lock: a request too long for its slot must not wait behind another
    # model's turn just to be refused.
    try:
        prompt_tokens = fit_openai_request(served, payload, JCODE_ROLE)
    except SlotCapError as exc:
        return JSONResponse(status_code=400, content=context_length_exceeded(exc))
    pool_guard = getattr(request.app.state, "kv_pool_guard", None)

    residency = getattr(request.app.state, "residency", None)
    # One model loading/serving at a time on the box: hold the swap lock across BOTH the
    # evict-to-budget and the streamed completion, so a concurrent request for a different
    # model waits (then cold-swaps) instead of loading a second model on top. The lock is
    # created on app.state at startup; absent only in unit tests that drive the router
    # directly, where a nullcontext keeps the single-request path working.
    swap_lock = getattr(request.app.state, "jcode_llm_swap_lock", None)
    # The gateway HTTP client is injectable (app.state) so a test can fake the upstream
    # without patching global httpx; defaults to a real client against the gateway.
    factory = getattr(request.app.state, "jcode_llm_client_factory", None) or httpx.AsyncClient
    client = factory(base_url=gateway_url.rstrip("/"), timeout=_TIMEOUT)
    stream = bool(payload.get("stream"))

    async def relay() -> AsyncIterator[bytes]:
        nonlocal prompt_tokens
        guard = swap_lock if swap_lock is not None else contextlib.nullcontext()
        # The guard's placement and a remap's re-fit run under the swap lock, after the 200
        # headers are out (placing before them would hold the lock for a response that may
        # never be iterated). So their refusals are written into the body as OpenAI errors —
        # a client that sees a cut stream or an empty 200 retries blind.
        try:
            async with guard:
                # Evict-to-budget for the chosen model BEFORE the gateway loads it on the
                # forwarded request; both inside the lock so it can't be swapped out mid-stream.
                # Best-effort — a residency hiccup degrades to the gateway's own load. But a
                # deliberate over-box refusal (the model can't fit RAM) propagates: better to
                # fail this swap than crash the box loading a model that can't fit.
                admitted: str | None = None
                if residency is not None:
                    try:
                        # Send what was ADMITTED: a switch between our engine read and
                        # residency's would otherwise admit one model and send another.
                        admitted = await residency.ensure_room(served)
                    except (ResidencyError, gpu_guard.GpuBudgetError):
                        # GpuBudgetError joins ResidencyError here, and the omission was the
                        # worst kind: it is not a subclass, so it fell to the blanket arm,
                        # was logged as a "housekeeping" hiccup, and execution CONTINUED to
                        # the POST below — which makes llama-swap load the model on demand,
                        # with no admission, no device pre-flight and no watchdog. A DEVICE
                        # REFUSAL was converted into precisely the unguarded load the guard
                        # exists to prevent, on the box whose failure mode is a power cycle.
                        raise
                    except Exception:  # noqa: BLE001 - housekeeping never fails a completion
                        log.warning("jcode-llm ensure_room failed model=%s", served, exc_info=True)
                if admitted and admitted != served:
                    payload["model"] = admitted
                    # The engine switched under the request: the cap checked above was the
                    # other model's.
                    prompt_tokens = fit_openai_request(admitted, payload, JCODE_ROLE)
                # Judged on the model actually sent, after admission, like the router's.
                level = _engine_level(efforts, task, str(payload["model"]))
                if level is not None:
                    _apply_level(payload, level)
                # Stream the gateway's response back verbatim (SSE or whole JSON). The
                # gateway is unauthenticated on the internal network — no upstream credential.
                async with (
                    pinned_request(
                        pool_guard,
                        str(payload["model"]),
                        payload,
                        prompt_tokens,
                        JCODE_ROLE,
                        placer=getattr(request.app.state, "kv_prefix", None),
                    ),
                    model_calls.track(
                        model_calls.CODE,
                        "planning" if task == JCODE_PLANNER_TASK else "coding",
                        model=str(payload["model"]),
                        task=task,
                    ) as call,
                    client.stream("POST", "/chat/completions", json=payload) as upstream,
                ):
                    if getattr(upstream, "status_code", 200) >= 400:
                        call.failed(f"gateway HTTP {upstream.status_code}")
                    async for chunk in upstream.aiter_raw():
                        yield chunk
        except SlotCapError as exc:
            log.warning("jcode-llm request too long for its slot: %s", exc)
            yield error_bytes(context_length_exceeded(exc), stream=stream)
        except KvPoolBusyError as exc:
            log.warning("jcode-llm request deferred, KV pool busy: %s", exc)
            yield error_bytes(pool_busy(exc), stream=stream)
        finally:
            await client.aclose()

    media = "text/event-stream" if stream else "application/json"
    return StreamingResponse(relay(), media_type=media)


# --- SearXNG search bridge (docs/plans/JCODE_GROK_INTERNET_PLAN.md) -----------------------
#
# The sandbox's grok/claude reach the box's SearXNG through here: the sandbox sits on the
# `jcode` network and can't touch searxng (on `internal`), but this api is the one peer on
# both, so it bridges. Shell helpers on PATH (web-search / web-fetch) POST to these routes
# with the same shared bearer the model calls already use. Only the model-supplied query /
# URL leaves — through the owner's own searxng — the same no-owner-data posture as jerv's
# web tools. Responses are pre-rendered text so the helper just prints them to the shell.

_SEARCH_MAX = 10
_SEARCH_DEFAULT = 6


def _json_body(raw: bytes) -> dict:
    try:
        payload = json.loads(raw or b"{}")
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid JSON body") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="request body must be a JSON object")
    return payload


@router.post("/jcode/llm/v1/web_search")
async def web_search(request: Request) -> Response:
    """SearXNG-backed web search for the in-sandbox CLIs. 503 when searxng isn't configured,
    400 for an empty query, 502 when the search service is unreachable."""
    _authorize(request)
    client = getattr(request.app.state, "searxng", None)
    if client is None or not (getattr(request.app.state.settings, "searxng_url", "") or ""):
        raise HTTPException(status_code=503, detail="web search is not configured")
    payload = _json_body(await request.body())
    query = str(payload.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query is required")
    try:
        limit = int(payload.get("limit") or _SEARCH_DEFAULT)
    except (TypeError, ValueError):
        limit = _SEARCH_DEFAULT
    limit = max(1, min(limit, _SEARCH_MAX))
    try:
        hits = (await client.search(query, limit)).hits
    except WebSearchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not hits:
        return Response(content=f"No web results for '{query}'.\n", media_type="text/plain")
    body = "Web results:\n" + "\n".join(f"- {h.title}\n  {h.url}\n  {h.snippet}" for h in hits)
    return Response(content=body + "\n", media_type="text/plain")


@router.post("/jcode/llm/v1/web_fetch")
async def web_fetch(request: Request) -> Response:
    """Fetch-and-extract a URL for the in-sandbox CLIs, mirroring jerv's web_fetch. 503 when
    the fetcher isn't configured, 400 for a missing url, 502 when the fetch fails."""
    _authorize(request)
    fetcher = getattr(request.app.state, "web_fetcher", None)
    if fetcher is None:
        raise HTTPException(status_code=503, detail="web fetch is not configured")
    payload = _json_body(await request.body())
    url = str(payload.get("url") or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="url is required")
    try:
        result = await fetcher.fetch(url)
    except WebFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not result.text:
        # An un-rendered JS app is not an empty page — the in-sandbox CLI gets the same
        # diagnosis jerv's web_fetch does, or it will burn its turns re-fetching the URL.
        empty = (
            JS_SHELL_MESSAGE.format(url=url)
            if result.js_shell
            else (f"That page ({url}) had no readable text.")
        )
        return Response(content=f"{empty}\n", media_type="text/plain")
    header = f"# {result.title}\n{result.url}\n\n" if result.title else f"{result.url}\n\n"
    body = header + result.text
    if result.js_shell:
        body += f"\n\n{JS_SHELL_NOTE}"
    if result.links:
        links = "\n".join(f"- {u}" for u in result.links)
        body += f"\n\nLinks on this page (web-fetch any of these to follow it):\n{links}"
    return Response(content=body + "\n", media_type="text/plain")


async def _ocr_pdf_bytes(client: object, data: bytes) -> str:
    """OCR a PDF page by page (rasterize in the api, one image per page to the sidecar)."""
    images = await asyncio.to_thread(pdf_page_images, data)
    parts: list[str] = []
    for number, png in enumerate(images, start=1):
        page = (await client.ocr(png, "image/png")).text.strip()  # type: ignore[attr-defined]
        if page:
            parts.append(f"[page {number}]\n{page}")
    return "\n\n".join(parts)


@router.post("/jcode/llm/v1/ocr")
async def ocr(request: Request) -> Response:
    """Deterministic OCR for the sandbox CLIs via the on-box RapidOCR sidecar — the sandbox
    can't reach it directly (it's on `internal`), so this api bridges. Raw image/PDF bytes in
    the body; a PDF is rasterized and read page by page. Unlike web-search this has no
    per-session gate — it's an offline, local read (docs/plans/RAPIDOCR_PLAN.md)."""
    _authorize(request)
    client = getattr(request.app.state, "rapidocr", None)
    if client is None:
        raise HTTPException(status_code=503, detail="OCR is not configured")
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="empty body")
    content_type = request.headers.get("content-type", "")
    is_pdf = content_type.startswith("application/pdf") or data[:5] == b"%PDF-"
    try:
        text = await _ocr_pdf_bytes(client, data) if is_pdf else (await client.ocr(data)).text
    except OcrServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    text = text.strip()
    return Response(
        content=(text + "\n") if text else "No legible text was found.\n",
        media_type="text/plain",
    )
