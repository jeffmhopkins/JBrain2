"""What a Coder sandbox may send the shared model server (CODER_SESSIONS_PLAN §3 step 8).

A security path, held to 100% coverage: the sandbox is hostile, and llama-server sits on
`internal` beside the database. Every check here runs before anything reaches it:

- the peer is a gateway on `coder_core` (never the bridge, the egress or the api itself);
- the body is capped before it is read whole, and parsed off the event loop;
- only the OpenAI chat-completion fields pass; llama-server extras (`grammar`,
  `json_schema`, `lora`, `n_probs`, ...) are dropped, and so is every unknown message key;
- message content is text, plus a session's images (C6b's screenshots, the images the
  owner attaches): an image part would be fetched or decoded by the model server, off the
  egress fence, so only an inline PNG in a user message, under a size cap, is let through,
  to be re-encoded by the supervisor before llama-server sees it (`llm_route`), and only
  the newest few are kept; any other image becomes a line of text saying it was left out;
- tools are allowed by name AND canonical `parameters` schema, as recorded from the pinned
  OpenCode build (llama-server compiles each schema into a grammar, and bounds alone leave
  too many ways to blow that up); a desktop session's set adds the desktop's recorded
  tools (C6b); descriptions are only capped, since OpenCode writes repo
  content into some of them.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import ipaddress
import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

from starlette.requests import Request

LLM_BODY_CAP: Final = 8 * 1024 * 1024
# A desktop session's history carries its screenshots (C6b); the gateway holds the same.
DESKTOP_LLM_BODY_CAP: Final = 24 * 1024 * 1024
MCP_BODY_CAP: Final = 256 * 1024
MAX_TOOLS: Final = 64
MAX_TOOLS_BYTES: Final = 256 * 1024
MAX_DESCRIPTION_BYTES: Final = 8 * 1024
CODER_MAX_TOKENS: Final = 32_768
# OpenCode's `small_model` (titles, summaries): served by the session's own model.
SMALL_ALIAS: Final = "coder-small"

CORE_NET: Final = ipaddress.ip_network("10.230.0.0/24")
# The bridge's host-side address (shared by every host-networked service), coder-egress,
# and the api itself: none of them is a gateway.
_NOT_GATEWAYS: Final = frozenset(
    ipaddress.ip_address(a) for a in ("10.230.0.0", "10.230.0.1", "10.230.0.2", "10.230.0.3")
) | {CORE_NET.broadcast_address}

_FIELDS: Final = frozenset(
    {
        "model",
        "messages",
        "tools",
        "tool_choice",
        "stream",
        "stream_options",
        "temperature",
        "top_p",
        "max_tokens",
        "stop",
        "reasoning_effort",
    }
)
_ROLES: Final = frozenset({"system", "user", "assistant", "tool"})
_EFFORTS: Final = frozenset({"none", "minimal", "low", "medium", "high"})
_TOOL_CHOICES: Final = frozenset({"auto", "none", "required"})
# A session's images (C6b's screenshots, the owner's attachments): an inline PNG, never a
# URL, at most the decoder's input cap, and only the newest few in any one request (each
# costs the model up to `local_catalog.VISION_MAX_IMAGE_TOKENS` of context; OpenCode
# resends the whole history).
PNG_DATA_PREFIX: Final = "data:image/png;base64,"
MAX_PNG_BYTES: Final = 4 * 1024 * 1024
MAX_IMAGES: Final = 4
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
OLDER_IMAGE_TEXT: Final = "[an earlier image, left out to save context]"
OTHER_IMAGE_TEXT: Final = "[an image left out: only inline PNG images reach the model]"
_MAX_STOPS: Final = 4
_MAX_STOP_CHARS: Final = 256

TOOLS_FILE: Final = Path(__file__).with_name("opencode_tools.json")
# What a desktop session's OpenCode adds (C6b), recorded the same way; allowed on top of
# TOOLS_FILE only for a token whose session has the desktop on.
DESKTOP_TOOLS_FILE: Final = Path(__file__).with_name("opencode_desktop_tools.json")


class Refused(Exception):
    """A request the coder route answers itself. `kind` feeds the smoke's counters."""

    def __init__(self, status: int, message: str, *, kind: str = "shape", code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.kind = kind
        self.code = code or "invalid_request"

    def body(self) -> dict[str, Any]:
        return {
            "error": {"message": self.message, "type": "invalid_request_error", "code": self.code}
        }


def peer_allowed(host: str | None) -> bool:
    """A gateway's own address on `coder_core`, and nothing else. uvicorn trusts forwarded
    headers only from 127.0.0.1, so `request.client.host` is the TCP peer."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is None:
            return False
        ip = ip.ipv4_mapped
    return ip in CORE_NET and ip not in _NOT_GATEWAYS


def bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header[:7].lower() == "bearer " else ""


async def read_capped(request: Request, cap: int) -> bytes:
    """The body, refused with 413 as soon as it passes `cap` — before it is held whole."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > cap:
                raise Refused(413, f"request body over {cap} bytes", code="body_too_large")
        except ValueError:
            raise Refused(400, "malformed content-length") from None
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > cap:
            raise Refused(413, f"request body over {cap} bytes", code="body_too_large")
        chunks.append(chunk)
    return b"".join(chunks)


async def parse_object(raw: bytes) -> dict[str, Any]:
    """JSON parsed in a thread: a crafted 8 MiB body must not stall the event loop."""
    try:
        value = await asyncio.to_thread(json.loads, raw or b"{}")
    except (ValueError, RecursionError):
        raise Refused(400, "invalid JSON body") from None
    if not isinstance(value, dict):
        raise Refused(400, "request body must be a JSON object")
    return value


def canonical(schema: object) -> str:
    return json.dumps(schema, sort_keys=True, separators=(",", ":"))


def parse_tool_file(data: object) -> dict[str, str]:
    """name -> canonical `parameters` schema from the recorder's file.

    Takes `{"tools": {name: schema}}` (schema an object or its canonical string), the same
    as a list of `{"name", "parameters"}`, or a bare `{name: schema}` mapping; anything it
    cannot read is left out, which refuses that tool (fail closed)."""
    tools = data.get("tools", data) if isinstance(data, Mapping) else None
    if isinstance(tools, list):
        tools = {
            t.get("name"): t.get("parameters", t.get("schema"))
            for t in tools
            if isinstance(t, Mapping)
        }
    out: dict[str, str] = {}
    if not isinstance(tools, Mapping):
        return out
    for name, schema in tools.items():
        if not isinstance(name, str):
            continue
        if isinstance(schema, str):
            try:
                schema = json.loads(schema)
            except ValueError:
                continue
        if isinstance(schema, Mapping):
            out[name] = canonical(schema)
    return out


@cache
def recorded_tools(path: Path = TOOLS_FILE) -> dict[str, str]:
    """The checked-in tool set; empty (every tool refused) when the file is missing."""
    try:
        return parse_tool_file(json.loads(path.read_text()))
    except (OSError, ValueError):
        return {}


@dataclass(frozen=True)
class Image:
    """An image still to be re-encoded: where its part sits, and its PNG bytes."""

    message: int
    part: int
    png: bytes


@dataclass(frozen=True)
class Checked:
    """A request cleaned for llama-server, and what the caller still needs from it."""

    payload: dict[str, Any]
    stream: bool
    small: bool
    images: tuple[Image, ...] = ()
    left_out: int = 0
    # OpenCode's context compaction: its answer is a work-state summary for the model,
    # which the chat folds into one row instead of showing as the reply (`is_compaction`).
    compaction: bool = False


def _number(value: object, name: str, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= high:
        raise Refused(400, f"`{name}` must be a number from 0 to {high:g}")
    return value


def _max_tokens(value: object) -> int | None:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return min(value, CODER_MAX_TOKENS)


def _stop(value: object) -> str | list[str]:
    items = [value] if isinstance(value, str) else value
    if (
        not isinstance(items, list)
        or len(items) > _MAX_STOPS
        or not all(isinstance(s, str) and len(s) <= _MAX_STOP_CHARS for s in items)
    ):
        raise Refused(400, "`stop` must be up to 4 short strings")
    return value if isinstance(value, str) else list(items)


def _png(part: Mapping[str, Any]) -> bytes | None:
    """The PNG of an inline `image_url` part, or None for any other image."""
    image = part.get("image_url")
    url = image.get("url") if isinstance(image, Mapping) else None
    if not isinstance(url, str) or not url.startswith(PNG_DATA_PREFIX):
        return None
    if len(url) - len(PNG_DATA_PREFIX) > (MAX_PNG_BYTES + 2) // 3 * 4:
        return None
    try:
        data = base64.b64decode(url[len(PNG_DATA_PREFIX) :], validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if data.startswith(_PNG_SIGNATURE) else None


@dataclass
class _Found:
    """The PNG images as they are read, and how many other images became text."""

    images: list[Image]
    left_out: int = 0


def _content(
    value: object, found: _Found, at: int, *, keep: bool = True
) -> str | list[dict[str, Any]] | None:
    """A PNG part of a user message (`keep`) is noted in `found` for re-encoding; any
    other image part becomes a line of text, never a refusal, since OpenCode resends the
    history and one refused part would refuse every later call. Any other part is
    refused."""
    if value is None or isinstance(value, str):
        return value
    if not isinstance(value, list):
        raise Refused(400, "message content must be a string or a list of parts")
    parts: list[dict[str, Any]] = []
    for part in value:
        kind = part.get("type") if isinstance(part, dict) else None
        if isinstance(part, dict) and kind == "image_url":
            png = _png(part) if keep else None
            if png is None:
                found.left_out += 1
                parts.append({"type": "text", "text": OTHER_IMAGE_TEXT})
            else:
                found.images.append(Image(at, len(parts), png))
                parts.append({"type": "image_url", "image_url": {"url": ""}})
            continue
        if not isinstance(part, dict) or kind != "text":
            raise Refused(
                400, "only text content parts are accepted", kind="image", code="unsupported_part"
            )
        text = part.get("text")
        if not isinstance(text, str):
            raise Refused(400, "a text part needs a string `text`")
        parts.append({"type": "text", "text": text})
    return parts


def _tool_calls(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise Refused(400, "`tool_calls` must be a list")
    calls: list[dict[str, Any]] = []
    for call in value:
        function = call.get("function") if isinstance(call, dict) else None
        if (
            not isinstance(call, dict)
            or not isinstance(call.get("id"), str)
            or not isinstance(function, dict)
            or not isinstance(function.get("name"), str)
            or not isinstance(function.get("arguments"), str)
        ):
            raise Refused(400, "malformed tool call")
        calls.append(
            {
                "id": call["id"],
                "type": "function",
                "function": {"name": function["name"], "arguments": function["arguments"]},
            }
        )
    return calls


def _message(value: object, found: _Found, at: int) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("role") not in _ROLES:
        raise Refused(400, "each message needs a known role")
    # OpenCode puts a tool's screenshot in a user message right after the tool result.
    keep = value["role"] == "user"
    out: dict[str, Any] = {
        "role": value["role"],
        "content": _content(value.get("content"), found, at, keep=keep),
    }
    if "tool_calls" in value and value["tool_calls"] is not None:
        out["tool_calls"] = _tool_calls(value["tool_calls"])
    for key in ("tool_call_id", "name", "reasoning_content"):
        if key in value and value[key] is not None:
            if not isinstance(value[key], str):
                raise Refused(400, f"`{key}` must be a string")
            out[key] = value[key]
    return out


def _tools(value: object, allowed: Mapping[str, str]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise Refused(400, "`tools` must be a list", kind="tool_schema")
    if len(value) > MAX_TOOLS:
        raise Refused(400, f"more than {MAX_TOOLS} tools", kind="tool_schema", code="tools")
    if len(canonical(value).encode()) > MAX_TOOLS_BYTES:
        raise Refused(400, "tool list over 256 KiB", kind="tool_schema", code="tools")
    tools: list[dict[str, Any]] = []
    for tool in value:
        function = tool.get("function") if isinstance(tool, dict) else None
        if (
            not isinstance(tool, dict)
            or tool.get("type") != "function"
            or not isinstance(function, dict)
        ):
            raise Refused(400, "malformed tool", kind="tool_schema", code="tools")
        name = function.get("name")
        description = function.get("description", "")
        params = function.get("parameters", {})
        if not isinstance(description, str) or len(description.encode()) > MAX_DESCRIPTION_BYTES:
            raise Refused(400, "tool description over 8 KiB", kind="tool_schema", code="tools")
        recorded = allowed.get(name) if isinstance(name, str) else None
        if recorded is None or canonical(params) != recorded:
            raise Refused(
                400,
                f"tool {str(name)[:64]!r} is not in the recorded OpenCode tool set; a repo "
                "that adds its own tools or MCP servers gets no completions",
                kind="tool_schema",
                code="unknown_tool",
            )
        # Forward the recorded schema itself, so what llama-server compiles is byte-for-byte
        # the reviewed one.
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": json.loads(recorded),
                },
            }
        )
    return tools


def _tool_choice(value: object, names: set[str]) -> str | dict[str, Any]:
    if isinstance(value, str) and value in _TOOL_CHOICES:
        return value
    function = value.get("function") if isinstance(value, dict) else None
    if (
        isinstance(value, dict)
        and value.get("type") == "function"
        and isinstance(function, dict)
        and function.get("name") in names
    ):
        return {"type": "function", "function": {"name": function["name"]}}
    raise Refused(400, "unsupported `tool_choice`")


def _keep_newest(messages: list[dict[str, Any]], images: list[Image]) -> list[Image]:
    """The newest MAX_IMAGES images; each older one becomes a line of text."""
    for old in images[: max(0, len(images) - MAX_IMAGES)]:
        messages[old.message]["content"][old.part] = {"type": "text", "text": OLDER_IMAGE_TEXT}
    return images[-MAX_IMAGES:]


# The opening of OpenCode's compaction agent's system prompt (1.19.6), and of the user
# prompt its anchored-summary request ends with. OpenCode's ACP streams the summary as an
# ordinary `agent_message_chunk`, with nothing to mark it, so the request is where it shows.
# A sandbox that fakes either only gets its own text folded into a row.
COMPACTION_SYSTEM = "You are a context summarization agent."
COMPACTION_ASKS = (
    "Create a new anchored summary from the conversation history",
    "Construct a new summary that combines both.",
)
# How that user prompt opens, so an owner's message quoting an ask is not one.
COMPACTION_HEAD = "Here is the conversation so far:"


def _text_of(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)
        )
    return ""


def is_compaction(messages: list[dict[str, Any]]) -> bool:
    """Whether a completion is OpenCode summarizing the session to compact it."""
    system = next((m for m in messages if m["role"] == "system"), None)
    if system is not None and _text_of(system["content"]).lstrip().startswith(COMPACTION_SYSTEM):
        return True
    last = messages[-1]
    if last["role"] != "user":
        return False
    text = _text_of(last["content"])
    return text.lstrip().startswith(COMPACTION_HEAD) and any(a in text for a in COMPACTION_ASKS)


def check_completion(
    payload: Mapping[str, Any],
    model: str,
    allowed: Mapping[str, str],
) -> Checked:
    """The request as llama-server will get it, for a session whose model is `model`.
    Its images come back in `images`, their parts left with an empty URL for the caller
    to fill with the re-encoded PNG; never sent as they are."""
    requested = payload.get("model")
    if requested not in (model, SMALL_ALIAS):
        raise Refused(
            400, f"this session runs {model!r} (or {SMALL_ALIAS!r})", kind="model", code="model"
        )
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        raise Refused(400, "`messages` must be a non-empty list")
    found = _Found([])
    out: dict[str, Any] = {
        "model": model,
        "messages": [_message(m, found, i) for i, m in enumerate(messages)],
    }
    kept = _keep_newest(out["messages"], found.images)
    stream = payload.get("stream") is True
    out["stream"] = stream
    if stream:
        # Usage on the final chunk, for the session's own accounting.
        out["stream_options"] = {"include_usage": True}
    if payload.get("tools") is not None:
        out["tools"] = _tools(payload["tools"], allowed)
        if payload.get("tool_choice") is not None:
            names = {t["function"]["name"] for t in out["tools"]}
            out["tool_choice"] = _tool_choice(payload["tool_choice"], names)
    if payload.get("temperature") is not None:
        out["temperature"] = _number(payload["temperature"], "temperature", 2.0)
    if payload.get("top_p") is not None:
        out["top_p"] = _number(payload["top_p"], "top_p", 1.0)
    budget = _max_tokens(payload.get("max_tokens"))
    out["max_tokens"] = budget if budget is not None else CODER_MAX_TOKENS
    if payload.get("stop") is not None:
        out["stop"] = _stop(payload["stop"])
    effort = payload.get("reasoning_effort")
    if isinstance(effort, str) and effort in _EFFORTS:
        out["reasoning_effort"] = effort
    assert set(out) <= _FIELDS
    return Checked(
        out,
        stream,
        requested == SMALL_ALIAS,
        tuple(kept),
        found.left_out,
        compaction=is_compaction(out["messages"]),
    )
