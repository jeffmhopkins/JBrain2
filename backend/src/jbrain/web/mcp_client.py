"""A minimal MCP client over the streamable HTTP transport, for the `browser` sidecar.

The browse sub-agent (docs/plans/BROWSER_AGENT_PLAN.md) needs exactly four MCP operations
against one server it runs: open a session, list tools, call a tool, close the session. That
is a few JSON-RPC requests over the httpx the backend already ships, so this is written out
rather than pulling the `mcp` SDK (and its anyio/starlette/sse stack) into the api for one
caller — DEVELOPMENT.md's zero-new-dep default. The server may answer a request with plain
JSON or with a `text/event-stream` carrying the response among notifications; both are
handled, and nothing the server sends is ever treated as a request for us to act on.

Each `McpSession` is one MCP session, which playwright-mcp maps to its own isolated browser
context, so one browse run never sees another's tabs or cookies.

The owner's JStream studio (`jbrain.jstream`) is the second server: the same four operations,
plus a bearer token, a pinned TLS context and the full tool definitions, which is why those
are parameters here rather than a second client.
"""

from __future__ import annotations

import base64
import binascii
import json
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Any

import httpx
import structlog

log = structlog.get_logger()

PROTOCOL_VERSION = "2025-06-18"
_SESSION_HEADER = "mcp-session-id"
_ACCEPT = "application/json, text/event-stream"
# A tool result larger than this is cut before it reaches anything else. A busy page's
# accessibility tree can run to hundreds of kilobytes; the caller prunes it further.
MAX_RESULT_CHARS = 400_000
# Image blocks kept from one result, and the largest kept: a JStream frame sheet is one PNG
# whose longest side is at most 1280, far under this.
MAX_RESULT_IMAGES = 4
MAX_IMAGE_BYTES = 8 * 1024 * 1024


class McpError(RuntimeError):
    """The MCP server was unreachable, refused the session, or answered malformed.
    `status` is the HTTP status when the server answered one; `connect` is True only when
    no connection was made (TLS failure included), so the request certainly never ran;
    `refused` is True when the server answered with a JSON-RPC error, so it saw the
    request and declined it. Anything else (a read timeout, a dropped body) may have run."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        connect: bool = False,
        refused: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.connect = connect
        self.refused = refused


@dataclass(frozen=True)
class McpImage:
    """One image block of a tool result, decoded: its declared MIME type and bytes. The
    bytes are the server's claim; a caller sniffs them before trusting the type."""

    mime_type: str
    data: bytes


@dataclass(frozen=True)
class McpToolResult:
    """A tool call's text content, whether the server flagged it as an error, how many image
    blocks it carried, and the first `MAX_RESULT_IMAGES` of them decoded (an oversized or
    undecodable block is counted, not kept)."""

    text: str
    is_error: bool
    images: int = 0
    image_blocks: tuple[McpImage, ...] = ()


def _parse_sse(body: str) -> list[dict[str, Any]]:
    """The JSON-RPC messages in a `text/event-stream` body (each event's `data:` lines)."""
    messages: list[dict[str, Any]] = []
    data: list[str] = []

    def flush() -> None:
        if data:
            try:
                parsed = json.loads("\n".join(data))
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                messages.append(parsed)
            data.clear()

    for line in body.splitlines():
        if not line.strip():
            flush()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    flush()
    return messages


def _response_for(
    resp: httpx.Response, request_id: int, label: str = "the browser server"
) -> dict[str, Any]:
    """Pick the JSON-RPC response to `request_id` out of a JSON or SSE reply."""
    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        messages = _parse_sse(resp.text)
    else:
        try:
            parsed = resp.json()
        except ValueError as exc:
            raise McpError(f"{label} answered with something other than JSON") from exc
        messages = parsed if isinstance(parsed, list) else [parsed]
    for message in messages:
        if isinstance(message, dict) and message.get("id") == request_id:
            if "error" in message:
                error = message["error"]
                detail = error.get("message") if isinstance(error, dict) else error
                raise McpError(f"{label} refused the request: {detail}", refused=True)
            result = message.get("result")
            if not isinstance(result, dict):
                raise McpError(f"{label} sent a response with no result")
            return result
    raise McpError(f"{label} sent no response to the request")


def _image(part: Mapping[str, Any]) -> McpImage | None:
    raw = part.get("data")
    if not isinstance(raw, str) or len(raw) > MAX_IMAGE_BYTES * 4 // 3 + 4:
        return None
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        return None
    return McpImage(mime_type=str(part.get("mimeType") or ""), data=data) if data else None


def _tool_text(result: Mapping[str, Any]) -> McpToolResult:
    """Flatten a `tools/call` result to its text parts and its image blocks. The browse loop
    reads only the text (its sidecar runs with `--image-responses omit` anyway); JStream's
    snapshots come back as images."""
    parts = result.get("content") or []
    texts = [
        str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("type") == "text"
    ]
    text = "\n".join(texts)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS]
    image_parts = [p for p in parts if isinstance(p, dict) and p.get("type") == "image"]
    decoded = (_image(p) for p in image_parts[:MAX_RESULT_IMAGES])
    return McpToolResult(
        text=text,
        is_error=bool(result.get("isError")),
        images=len(image_parts),
        image_blocks=tuple(i for i in decoded if i is not None),
    )


class McpSession:
    """One MCP session: `async with client.session() as s: await s.call_tool(...)`."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        url: str,
        *,
        label: str = "the browser server",
        client_name: str = "jbrain-browse",
        max_response_bytes: int | None = None,
    ) -> None:
        self._http = http
        self._url = url
        self._label = label
        self._client_name = client_name
        self._max_response_bytes = max_response_bytes
        self._session_id: str | None = None
        self._next_id = 0

    def _headers(self) -> dict[str, str]:
        headers = {"accept": _ACCEPT, "content-type": "application/json"}
        if self._session_id is not None:
            headers[_SESSION_HEADER] = self._session_id
            headers["mcp-protocol-version"] = PROTOCOL_VERSION
        return headers

    async def _post(self, payload: dict[str, Any]) -> httpx.Response:
        try:
            resp = await self._http.post(self._url, json=payload, headers=self._headers())
        except httpx.HTTPError as exc:
            raise McpError(
                f"{self._label} is unreachable: {exc!r}",
                # A connect timeout sent nothing either; it is how a vanished address fails.
                connect=isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)),
            ) from exc
        if resp.status_code >= 400:
            raise McpError(
                f"{self._label} answered HTTP {resp.status_code}", status=resp.status_code
            )
        if self._max_response_bytes is not None and len(resp.content) > self._max_response_bytes:
            raise McpError(f"{self._label} answered with more than the client accepts")
        return resp

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        resp = await self._post(payload)
        return _response_for(resp, request_id, self._label)

    async def open(self) -> None:
        self._next_id += 1
        request_id = self._next_id
        resp = await self._post(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": self._client_name, "version": "1"},
                },
            }
        )
        _response_for(resp, request_id, self._label)
        self._session_id = resp.headers.get(_SESSION_HEADER)
        await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def list_tools(self) -> list[str]:
        return [str(t["name"]) for t in await self.tool_definitions()]

    async def tool_definitions(self) -> list[dict[str, Any]]:
        """Every tool the server offers, as it defines them (name, description, inputSchema,
        annotations), following `nextCursor` pages."""
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(50):
            result = await self.request("tools/list", {"cursor": cursor} if cursor else None)
            page = result.get("tools") or []
            tools.extend(t for t in page if isinstance(t, dict) and t.get("name"))
            cursor = result.get("nextCursor")
            if not isinstance(cursor, str) or not cursor:
                break
        return tools

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> McpToolResult:
        result = await self.request("tools/call", {"name": name, "arguments": dict(arguments)})
        return _tool_text(result)

    async def close(self) -> None:
        """End the session so the server frees its browser context. Best-effort: a server
        that already dropped it (an idle timeout, a restart) is not an error here."""
        if self._session_id is None:
            return
        try:
            await self._http.delete(self._url, headers=self._headers())
        except httpx.HTTPError:
            log.info("mcp.close_failed", server=self._label, exc_info=True)
        self._session_id = None


class McpHttpClient:
    """Opens sessions against one MCP server URL. `transport` is injected in tests."""

    def __init__(
        self,
        url: str,
        *,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        headers: Mapping[str, str] | None = None,
        verify: ssl.SSLContext | bool = True,
        label: str = "the browser server",
        client_name: str = "jbrain-browse",
        max_response_bytes: int | None = None,
    ) -> None:
        self.url = url
        self.max_response_bytes = max_response_bytes
        self._timeout = timeout
        self._transport = transport
        self._headers = dict(headers or {})
        self._verify = verify
        self.label = label
        self.client_name = client_name

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def session(self) -> _SessionScope:
        return _SessionScope(self)

    def _http(self) -> httpx.AsyncClient:
        # No proxy from the environment: the sidecar is on the box's own network, and the
        # api's HTTP(S)_PROXY (if any) is for the open web, not for reaching it.
        return httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            trust_env=False,
            headers=self._headers,
            verify=self._verify,
        )


class _SessionScope:
    """The async context manager behind `McpHttpClient.session()`."""

    def __init__(self, client: McpHttpClient) -> None:
        self._client = client
        self._http: httpx.AsyncClient | None = None
        self._session: McpSession | None = None

    async def __aenter__(self) -> McpSession:
        if not self._client.configured:
            raise McpError(f"no {self._client.label.removeprefix('the ')} is configured")
        self._http = self._client._http()
        self._session = McpSession(
            self._http,
            self._client.url,
            label=self._client.label,
            client_name=self._client.client_name,
            max_response_bytes=self._client.max_response_bytes,
        )
        try:
            await self._session.open()
        except BaseException:
            await self._http.aclose()
            raise
        return self._session

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if self._session is not None:
                await self._session.close()
        finally:
            if self._http is not None:
                await self._http.aclose()
