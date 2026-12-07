"""`/api/coder/mcp`: the stub MCP server a Coder sandbox's OpenCode sees (CODER_SESSIONS_PLAN
C1). Streamable HTTP, JSON responses only.

It already lists C3's final tools with their final schemas (`mcp_tools.json`, the same file
the build-time recorder serves to OpenCode, so the recorded tool set is the one C3 ships)
and answers every call "not available yet". `GET` (the optional server-to-client stream) is
405, which the spec defines as "this server offers no stream".
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from jbrain.coder.llm_route import gate
from jbrain.coder.request_check import MCP_BODY_CAP, Refused, parse_object, read_capped

router = APIRouter()

TOOLS_FILE: Final = Path(__file__).with_name("mcp_tools.json")
PROTOCOL_VERSION: Final = "2025-06-18"
_SERVER: Final = {"name": "jbrain-coder", "version": "1"}
NOT_YET: Final = "This tool is not available yet in Coder sessions."


@cache
def mcp_tools(path: Path = TOOLS_FILE) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    tools = data.get("tools") if isinstance(data, dict) else None
    return list(tools) if isinstance(tools, list) else []


def _result(msg_id: object, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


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
    if method == "tools/call":
        return _result(msg_id, {"content": [{"type": "text", "text": NOT_YET}], "isError": True})
    return _rpc_error(msg_id, -32601, "method not found")


@router.post("/coder/mcp")
async def mcp_post(request: Request) -> Response:
    session = await gate(request)
    try:
        message = await parse_object(await read_capped(request, MCP_BODY_CAP))
    except Refused as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())
    if message.get("method") == "tools/call":
        session.stats.mcp_calls += 1
    reply = answer(message)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(reply)


@router.get("/coder/mcp")
async def mcp_get(request: Request) -> Response:
    await gate(request)
    return Response(status_code=405, headers={"Allow": "POST"})
