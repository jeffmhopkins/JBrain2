"""A Coder desktop session's tools, called by the api for Jerv (docs/plans/JERV_DESKTOP_PLAN.md
D1).

The call goes through the session's gateway (`POST /relay/desktop`, behind the relay secret)
to the relay's `/desktop`, which runs the in-sandbox desktop MCP server for that one call, so
the arguments meet the validation the Coder agent's own calls meet. The answer is
sandbox-written: read raw and capped, under one deadline for the whole call, and a screenshot
in it is never decoded here. It goes to the supervisor's re-encode (a throwaway, network-less
gVisor decoder) first, and only the PNG the supervisor wrote comes back.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
from dataclasses import dataclass
from typing import Any, Final

import httpx

from jbrain.coder import supervisor as coder_sup
from jbrain.coder import web_tools
from jbrain.coder.registry import SID_RE
from jbrain.coder.sessions import (
    RELAY_HEADER,
    CoderDeps,
    CoderRefused,
    SandboxRow,
    gateway_base,
)
from jbrain.db.session import SessionContext
from jbrain.settings_store import JERV_DESKTOP_SID_KEY, SqlSettingsStore

# The relay gives a call 30 s; the gateway and the network get a little more.
CALL_DEADLINE_S: Final = 40.0
# The relay's own answer limit (a 2 MiB screenshot as base64 in JSON), and a little slack.
ANSWER_CAP: Final = 4 * 1024 * 1024 + 4096
# The desktop MCP server's own screenshot cap, before base64.
MAX_PNG_BYTES: Final = 2 * 1024 * 1024
# A tool's words are sandbox-written and reach Jerv's context: a refusal or a "Clicked at
# 3,4" needs a line, not a flood.
MAX_TEXT_CHARS: Final = 400
TOOLS: Final = frozenset({"screenshot", "click", "drag", "scroll", "type", "key"})


class DesktopError(Exception):
    """The desktop could not be asked, or did not answer in shape: words for the model."""


@dataclass(frozen=True)
class DesktopResult:
    """A tool's answer: its text, whether the server called it an error, and a screenshot's
    PNG as the sandbox sent it (re-encode it before anything decodes it)."""

    text: str
    is_error: bool
    png: bytes | None = None


def parse_result(body: bytes) -> DesktopResult:
    """The relay's answer, an MCP tools/call result, in shape or DesktopError."""
    try:
        data = json.loads(body)
    except ValueError:
        raise DesktopError("the desktop answered something that isn't JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("content"), list):
        raise DesktopError("the desktop answered a malformed result")
    texts: list[str] = []
    png: bytes | None = None
    for part in data["content"]:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            texts.append(part["text"][:MAX_TEXT_CHARS])
        elif part.get("type") == "image" and png is None:
            raw = part.get("data")
            if not isinstance(raw, str) or len(raw) > MAX_PNG_BYTES * 4 // 3 + 4:
                continue
            try:
                png = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError):
                continue
    joined = " ".join(texts)[:MAX_TEXT_CHARS]
    return DesktopResult(joined, data.get("isError") is True, png)


async def call(
    deps: CoderDeps, row: SandboxRow, tool: str, arguments: dict[str, Any]
) -> DesktopResult:
    """One desktop tool on a running desktop session. DesktopError when it couldn't be
    asked or answered out of shape; a tool's own refusal is a result with `is_error`."""
    if tool not in TOOLS:
        raise DesktopError(f"no desktop tool {tool!r}")
    if not row.desktop or row.state != "running" or not row.gateway_ip:
        raise DesktopError("the desktop session isn't running with its desktop on")
    base = gateway_base(row.gateway_ip)
    secret = deps.relay_key.secret(row.sid, row.relay_generation)
    headers = {RELAY_HEADER: secret, "Accept-Encoding": "identity"}
    body = {"tool": tool, "arguments": arguments}

    async def post() -> tuple[int, bytes]:
        async with (
            deps.gateway_client(timeout=httpx.Timeout(CALL_DEADLINE_S, connect=5.0)) as client,
            client.stream("POST", f"{base}/relay/desktop", json=body, headers=headers) as resp,
        ):
            return resp.status_code, await web_tools.read_capped(resp, ANSWER_CAP)

    try:
        status, answer = await asyncio.wait_for(post(), CALL_DEADLINE_S)
    except TimeoutError:
        raise DesktopError("the desktop took too long to answer") from None
    except (httpx.HTTPError, web_tools.ToolError) as exc:
        raise DesktopError(f"the desktop didn't answer ({type(exc).__name__})") from None
    if status != 200:
        raise DesktopError(f"the desktop answered {status}: {_detail(answer)}")
    return parse_result(answer)


def _detail(body: bytes) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return "no detail"
    detail = data.get("detail") if isinstance(data, dict) else None
    return detail[:200] if isinstance(detail, str) and detail else "no detail"


async def reencode(deps: CoderDeps, png: bytes) -> bytes:
    """The supervisor's own PNG of a sandbox screenshot. DesktopError when it refused or
    couldn't be reached."""
    try:
        return await coder_sup.reencode(deps.supervisor, deps.token, png)
    except coder_sup.CoderSupervisorError as exc:
        raise DesktopError(f"the screenshot couldn't be checked ({exc})") from None


# --- which session is Jerv's (the owner's Settings and the debug console) ---------------------


async def jerv_state(deps: CoderDeps, store: SqlSettingsStore, ctx: SessionContext) -> dict:
    """The session Jerv may use, as the Coder routes show one, or nulls. A named session
    that has since been deleted reads as none."""
    sid = await store.jerv_desktop_sid(ctx)
    row = await deps.repo.get(ctx, sid) if sid else None
    return {"sid": row.sid if row else None, "session": row.public() if row else None}


async def give_jerv(
    deps: CoderDeps, store: SqlSettingsStore, ctx: SessionContext, sid: str | None
) -> dict:
    """Name `sid` as Jerv's desktop (None takes it back). CoderRefused for a session that
    isn't the owner's or runs without its desktop."""
    if sid is not None:
        row = await deps.repo.get(ctx, sid) if SID_RE.fullmatch(sid) else None
        if row is None:
            raise CoderRefused(404, "no such Coder session")
        if not row.desktop:
            raise CoderRefused(
                409, "that session runs without its desktop; restart it with the desktop first"
            )
    await store.upsert(ctx, JERV_DESKTOP_SID_KEY, sid)
    return await jerv_state(deps, store, ctx)
