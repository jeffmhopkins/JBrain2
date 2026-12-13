"""`/api/coder/mcp`: the MCP server a Coder sandbox's OpenCode sees (CODER_SESSIONS_PLAN C1,
C3). Streamable HTTP, JSON responses only.

It lists the tools with their schemas (`mcp_tools.json`, the same file the build-time
recorder serves to OpenCode) and runs them through `jbrain.coder.web_tools`: `web_search` on
the box's SearXNG with no hosted tier, `web_fetch` on Coder's own fetcher through
coder-egress, both capped per day. `GET` (the optional server-to-client stream) is 405,
which the spec defines as "this server offers no stream".

Both tools leave the box from the api (`web_fetch`) or through SearXNG (`web_search`), where
coder-egress cannot tell which session asked, so the session's network mode (C2b) is held
here, before anything runs: Off refuses both, Code refuses `web_search` and takes only a
`web_fetch` whose host is on the session's list (`jbrain.coder.netmode.mcp_refusal`), on the
URL asked for and again on every redirect hop. `ask` (a question for the owner,
`jbrain.coder.ask`) leaves nothing and runs in every mode.
"""

from __future__ import annotations

import json
import logging
from functools import cache
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from jbrain.coder import netmode
from jbrain.coder.ask import ANSWER, AskError, parse_ask
from jbrain.coder.llm_route import gate
from jbrain.coder.registry import CoderSession
from jbrain.coder.request_check import MCP_BODY_CAP, Refused, parse_object, read_capped
from jbrain.coder.web_tools import CoderFetcher, DailyCaps, ToolError, web_search

log = logging.getLogger(__name__)

router = APIRouter()

TOOLS_FILE: Final = Path(__file__).with_name("mcp_tools.json")
PROTOCOL_VERSION: Final = "2025-06-18"
_SERVER: Final = {"name": "jbrain-coder", "version": "1"}
UNAVAILABLE: Final = "Web tools are not available on this box."
TOOLS: Final = ("web_search", "web_fetch", "ask")


class CoderWeb:
    """What the tools run on: the daily caps, Coder's SearXNG client and its fetcher."""

    def __init__(self, search: Any, fetcher: CoderFetcher, caps: DailyCaps | None = None) -> None:
        self.search = search
        self.fetcher = fetcher
        self.caps = caps or DailyCaps()


@cache
def mcp_tools(path: Path = TOOLS_FILE) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    tools = data.get("tools") if isinstance(data, dict) else None
    return list(tools) if isinstance(tools, list) else []


def _result(msg_id: object, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _tool_error(msg_id: object, text: str) -> dict[str, Any]:
    return _result(msg_id, {"content": [{"type": "text", "text": text}], "isError": True})


async def _code_hosts(request: Request) -> tuple[str, ...]:
    """The owner's Code list, from the api's Coder wiring, else the default."""
    deps = getattr(request.app.state, "coder_deps", None)
    fetch = getattr(deps, "code_hosts", None)
    return await fetch() if fetch is not None else netmode.DEFAULT_CODE_HOSTS


async def _session_hosts(request: Request, session: CoderSession) -> tuple[str, ...]:
    if session.network_mode != "code":
        return ()
    # The same list coder-egress holds the session's own traffic to.
    _, hosts = netmode.effective_reach(
        "code", await _code_hosts(request), session.extra_hosts, session.repo_host
    )
    return hosts


async def mode_refusal(
    request: Request, session: CoderSession, message: dict[str, Any]
) -> dict[str, Any] | None:
    """A `tools/call` the session's network mode refuses, answered as a tool error; None
    when the mode allows it (or the message is not a tool call)."""
    if message.get("method") != "tools/call" or "id" not in message:
        return None
    params = message.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    arguments = params.get("arguments") if isinstance(params, dict) else None
    hosts = await _session_hosts(request, session)
    why = netmode.mcp_refusal(session.network_mode, tool, arguments, hosts)
    return None if why is None else _tool_error(message["id"], why)


async def call_tool(
    request: Request, session: CoderSession, message: dict[str, Any]
) -> dict[str, Any]:
    """Run a `tools/call` the mode already allowed; its result, or its error as text."""
    msg_id = message["id"]
    params = message.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    arguments = params.get("arguments", {}) if isinstance(params, dict) else None
    if tool not in TOOLS:
        return _rpc_error(msg_id, -32602, "unknown tool")
    if tool == "ask":
        # Nothing leaves the box and nothing runs: the question reaches the owner through
        # the turn's own events (acp_translate), so this only checks it and says stop.
        try:
            parse_ask(arguments)
        except AskError as exc:
            return _tool_error(msg_id, f"Not asked: {exc}.")
        return _result(msg_id, {"content": [{"type": "text", "text": ANSWER}], "isError": False})
    web: CoderWeb | None = getattr(request.app.state, "coder_web", None)
    if web is None:
        return _tool_error(msg_id, UNAVAILABLE)
    why = web.caps.take(str(tool), session.sid)
    if why is not None:
        return _tool_error(msg_id, why)
    hosts = await _session_hosts(request, session)
    mode = session.network_mode

    def allow(url: str) -> str | None:
        return netmode.mcp_refusal(mode, "web_fetch", {"url": url}, hosts)

    try:
        if tool == "web_search":
            text = await web_search(web.search, arguments)
        else:
            text = await web.fetcher.fetch(arguments, allow)
    except ToolError as exc:
        return _tool_error(msg_id, str(exc))
    except Exception:  # noqa: BLE001 — a hostile page must never take the route down
        log.warning("coder.mcp_tool_failed tool=%s", tool, exc_info=True)
        return _tool_error(msg_id, "The tool failed.")
    return _result(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})


def answer(message: dict[str, Any]) -> dict[str, Any] | None:
    """One JSON-RPC message's reply; None for a notification (no `id`)."""
    method = message.get("method")
    if "id" not in message:
        return None
    msg_id = message["id"]
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return _rpc_error(msg_id, -32600, "invalid request")
    if method == "initialize":
        params = message.get("params")
        asked = params.get("protocolVersion") if isinstance(params, dict) else None
        return _result(
            msg_id,
            {
                "protocolVersion": asked if isinstance(asked, str) else PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": _SERVER,
            },
        )
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": mcp_tools()})
    return _rpc_error(msg_id, -32601, "method not found")


def _is_call(message: dict[str, Any]) -> bool:
    return (
        message.get("method") == "tools/call"
        and "id" in message
        and message.get("jsonrpc") == "2.0"
    )


@router.post("/coder/mcp")
async def mcp_post(request: Request) -> Response:
    session = await gate(request)
    try:
        message = await parse_object(await read_capped(request, MCP_BODY_CAP))
    except Refused as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())
    if message.get("method") == "tools/call":
        session.stats.mcp_calls += 1
    reply = await mode_refusal(request, session, message)
    if reply is None and _is_call(message):
        reply = await call_tool(request, session, message)
    if reply is None:
        reply = answer(message)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(reply)


@router.get("/coder/mcp")
async def mcp_get(request: Request) -> Response:
    await gate(request)
    return Response(status_code=405, headers={"Allow": "POST"})
