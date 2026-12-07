#!/usr/bin/env python3
"""A stand-in for the gateway's sandbox side, for running OpenCode off the box.

Serves the gateway's exact paths on one port: `POST /llm/v1/chat/completions` and
`GET /llm/v1/models` as a fake OpenAI-compatible model, and `POST /mcp` as the stub MCP
server, listing the tools in `backend/src/jbrain/coder/mcp_tools.json` (the file the
api's stub serves verbatim, so OpenCode is shown here what it is shown on the box) and
answering every call "not available yet".

Two uses (CODER_SESSIONS_PLAN.md C1): `scripts/coder-record-tools.sh` records the
`tools` OpenCode sends, and a local run of `coder-smoke` gets a model that makes a few
real tool calls (`scripted`), so the ACP driver can be exercised without a llama-server.
Every request body is appended to `log` as one JSON line.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

NOT_AVAILABLE = "not available yet"


def _chunk(model: str, delta: dict[str, Any], finish: str | None = None) -> bytes:
    body = {
        "id": "chatcmpl-fake",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return b"data: " + json.dumps(body).encode() + b"\n\n"


def _usage_chunk(model: str) -> bytes:
    body = {
        "id": "chatcmpl-fake",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": model,
        "choices": [],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    return b"data: " + json.dumps(body).encode() + b"\n\n"


def _call(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": 0,
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def scripted_reply(body: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The fake model's next move: (text, one tool call or None).

    Driven by the transcript alone, so it is stateless: the number of assistant
    messages since the last user message says how far into the turn we are."""
    messages = body.get("messages") or []
    tools = {t.get("function", {}).get("name") for t in body.get("tools") or []}
    if not tools:
        return "Fixture session", None
    # OpenCode puts a tool's media (or, on a text-only model, the refusal of it) in a
    # user message right after the tool result; that is not the owner speaking.
    prompts = [
        i
        for i, m in enumerate(messages)
        if m.get("role") == "user" and (i == 0 or messages[i - 1].get("role") != "tool")
    ]
    last_user = prompts[-1] if prompts else -1
    step = sum(1 for m in messages[last_user + 1 :] if m.get("role") == "assistant")
    turn = len(prompts)
    plan: list[tuple[str, dict[str, Any]]]
    if turn <= 1:
        plan = [
            ("read", {"filePath": "README.md"}),
            ("read", {"filePath": "logo.png"}),
            ("bash", {"command": "ls", "description": "List files"}),
            (
                "write",
                {"filePath": "NOTES.md", "content": "smoke was here\n"},
            ),
        ]
    else:
        plan = [
            ("read", {"filePath": "NOTES.md"}),
            (
                "edit",
                {
                    "filePath": "NOTES.md",
                    "oldString": "smoke was here",
                    "newString": "smoke was here\nchecked",
                },
            ),
        ]
    if step < len(plan):
        name, args = plan[step]
        if name in tools:
            cwd = _cwd_hint(messages)
            if "filePath" in args and cwd:
                args = {**args, "filePath": f"{cwd}/{args['filePath']}"}
            return "", _call(f"call_{turn}_{step}", name, args)
    return f"Done with turn {turn}.", None


def _cwd_hint(messages: list[dict[str, Any]]) -> str | None:
    """OpenCode's system prompt names the working directory; tools want absolute
    paths, so the fake reads it back from there."""
    for m in messages:
        content = m.get("content")
        if m.get("role") == "system" and isinstance(content, str):
            for line in content.splitlines():
                stripped = line.strip()
                if stripped.lower().startswith("working directory:"):
                    return stripped.split(":", 1)[1].strip()
    return None


class FakeUpstream(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        addr: tuple[str, int],
        mcp_tools: dict[str, Any],
        log: Path,
        scripted: bool = False,
    ) -> None:
        super().__init__(addr, _Handler)
        self.mcp_tools = mcp_tools
        self.log_path = log
        self.scripted = scripted
        self.lock = threading.Lock()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client hanging up mid-keepalive is normal here; stay quiet."""

    def record(self, path: str, body: Any) -> None:
        with self.lock, self.log_path.open("a") as f:
            f.write(json.dumps({"path": path, "body": body}) + "\n")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def fake(self) -> FakeUpstream:
        return cast("FakeUpstream", self.server)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _json(self, status: int, body: Any, headers: dict[str, str] | None = None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> Any:
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    @property
    def route(self) -> str:
        """The gateway-side path; the api's own spelling (what the real gateway
        forwards to) maps onto it, so the fake can stand behind a real gateway too."""
        return self.path.removeprefix("/api/coder")

    def do_GET(self) -> None:
        if self.route == "/llm/v1/models":
            self._json(200, {"object": "list", "data": []})
            return
        # No server-initiated stream: the MCP spec lets a server answer 405 here.
        self._json(405 if self.route == "/mcp" else 404, {"error": "no"})

    def do_DELETE(self) -> None:
        self._json(405, {"error": "no"})

    def do_POST(self) -> None:
        body = self._body()
        self.fake.record(self.route, body)
        if self.route == "/llm/v1/chat/completions" and isinstance(body, dict):
            self._completion(body)
        elif self.route == "/mcp":
            self._mcp(body)
        else:
            self._json(404, {"error": "no"})

    def _completion(self, body: dict[str, Any]) -> None:
        model = str(body.get("model") or "fake")
        if self.fake.scripted:
            text, call = scripted_reply(body)
        else:
            text, call = "OK", None
        if not body.get("stream"):
            message: dict[str, Any] = {"role": "assistant", "content": text}
            if call:
                message["tool_calls"] = [
                    {k: v for k, v in call.items() if k != "index"}
                ]
            self._json(
                200,
                {
                    "id": "chatcmpl-fake",
                    "object": "chat.completion",
                    "created": 0,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": message,
                            "finish_reason": "tool_calls" if call else "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        out = [_chunk(model, {"role": "assistant", "reasoning_content": "Thinking."})]
        if text:
            out.append(_chunk(model, {"content": text}))
        if call:
            out.append(_chunk(model, {"tool_calls": [call]}))
        out.append(_chunk(model, {}, "tool_calls" if call else "stop"))
        out.append(_usage_chunk(model))
        out.append(b"data: [DONE]\n\n")
        self.wfile.write(b"".join(out))
        self.wfile.flush()
        self.close_connection = True

    def _mcp(self, msg: Any) -> None:
        if not isinstance(msg, dict) or "id" not in msg:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        method = msg.get("method")
        result: dict[str, Any]
        if method == "initialize":
            params = msg.get("params") or {}
            result = {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "jbrain", "version": "1"},
            }
        elif method == "tools/list":
            result = self.fake.mcp_tools
        elif method == "tools/call":
            result = {
                "content": [{"type": "text", "text": NOT_AVAILABLE}],
                "isError": True,
            }
        elif method == "ping":
            result = {}
        else:
            self._json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": msg["id"],
                    "error": {"code": -32601, "message": "method not found"},
                },
            )
            return
        self._json(200, {"jsonrpc": "2.0", "id": msg["id"], "result": result})


def serve(
    mcp_tools_path: Path,
    log: Path,
    scripted: bool = False,
    port: int = 0,
    host: str = "127.0.0.1",
) -> FakeUpstream:
    """Start the fake in a daemon thread and return it."""
    tools = json.loads(mcp_tools_path.read_text())
    server = FakeUpstream((host, port), tools, log, scripted)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
