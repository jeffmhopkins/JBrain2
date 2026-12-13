"""The proxy core code mode's two model routes share (CODER_SESSIONS_PLAN §5 C3): the jcode
sandbox's (`api/jcode_llm.py`) and a Coder session's (`coder/llm_route.py`). Here so C5 can
delete jcode's thin layer without breaking Coder: the owner's per-engine level for a code
role, and putting it on a request the way the adapter encodes a local call's.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from jbrain.llm import engine as engines
from jbrain.llm import local_catalog
from jbrain.llm.engine_effort import EngineEfforts
from jbrain.llm.openai_compat import apply_local_reasoning
from jbrain.llm.router import CODE_TIER


async def engine_efforts(request: Request) -> EngineEfforts | None:
    """The owner's per-engine levels (the router's own TTL cache), or None when unwired."""
    cache = getattr(request.app.state, "engine_efforts", None)
    if cache is None:
        return None
    try:
        return await cache.get()
    except Exception:  # noqa: BLE001 — a settings hiccup keeps grok's own level
        return None


def engine_level(efforts: EngineEfforts | None, task: str, served: str) -> str | None:
    """The owner's level for `task` on the engine `served` runs on — the role's row, else the
    "code" tier's — or None: a Standard model, or no row, and the request goes as grok sent it."""
    engine = local_catalog.engine_of(served)
    if efforts is None or engine == engines.STANDARD:
        return None
    level, _scope = efforts.resolve(engine, task, CODE_TIER)
    return level


def apply_level(payload: dict[str, Any], level: str) -> None:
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


def apply_replay(payload: dict[str, Any], efforts: EngineEfforts | None, served: str) -> None:
    """Show the model its own earlier thinking the way the adapter does for a chat turn, when
    its template can render it and the owner's LLM-screen toggle allows: OpenCode sends each
    step's `reasoning_content` back, and `preserve_thinking=true` keeps the template from
    dropping every trace before the newest user message. Without it a session's context fell
    at each turn's end, as the finished turn's thinking vanished from the prompt, the model
    lost its own working, and the follow-up re-read the slot from that turn's first step
    (owner, 2026-12-13). Toggle off: the traces are stripped, so none reaches the template."""
    engine = local_catalog.engine_of(served)
    allowed = efforts is None or engine == engines.STANDARD or efforts.replays(engine)
    if allowed and local_catalog.replays_reasoning(local_catalog.LOCAL_PROVIDER, served):
        kwargs = payload.get("chat_template_kwargs")
        if not isinstance(kwargs, dict):
            kwargs = payload["chat_template_kwargs"] = {}
        kwargs["preserve_thinking"] = True
        return
    for message in payload.get("messages") or []:
        if isinstance(message, dict):
            message.pop("reasoning_content", None)
