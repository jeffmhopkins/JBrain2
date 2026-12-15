"""The api's ACP client, over a Coder session's `/relay` (CODER_SESSIONS_PLAN §3 step 7): a
security path, held to 100% coverage.

The far end is OpenCode inside the sandbox, so it is hostile. The client advertises no
file-system and no terminal capability (`CLIENT_CAPABILITIES`), so every tool runs inside
the sandbox, and it answers only two agent-to-client methods: `session/update` (a
notification, handed to the runner, as is the relay's own `_jbrain/subagent`) and
`session/request_permission` (answered `allow`, and logged, since the config already allows
everything and one arriving means a config gap).
Every other request is refused with JSON-RPC's method-not-found; any other notification is
dropped. Each frame is checked before it is parsed: the WebSocket's `max_size` refuses one
over 8 MiB and its `max_queue` holds at most `MAX_QUEUE` (2) unread, so a flood buffers at
most ~16 MiB; a frame must carry the relay's 9-byte header; a line with more than
`MAX_CONTAINERS` (65,536) JSON objects and arrays is dropped unparsed (a dense 8 MiB line of
`{}` would otherwise become millions of dicts: a diff's text is strings, which cost what they
weigh, so real updates stay far below it); a line over 1 MiB is parsed off the event loop;
and only a JSON-RPC 2.0 object is acted on. The relay's hello must come within
`HELLO_TIMEOUT_S`, and a text frame after it (the relay's `gap` note, at most 4 KiB) counts
toward the caps like any frame.

The relay numbers every line; the client keeps the last sequence it read (`last_seq`) and
counts frames and bytes while `counting`, so the runner can hold a turn (or a `session/load`
replay) to its caps: past either, `cap_hit` is set and no further update is dispatched, while
answers to requests and the relay's own events still are, so a cancel after a cap is answered
rather than waited out.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import struct
from collections.abc import Awaitable, Callable
from typing import Any, Final, Protocol

log = logging.getLogger(__name__)

LINE_CAP: Final = 8 * 1024 * 1024
FRAME_CAP: Final = LINE_CAP + 16
OFF_LOOP: Final = 1024 * 1024
MAX_QUEUE: Final = 2
MAX_CONTAINERS: Final = 65_536
TEXT_CAP: Final = 4096
HELLO_TIMEOUT_S: Final = 30.0
# Past a cap, the longest agent line still parsed: an answer to a request is small.
ANSWER_CAP: Final = 64 * 1024
# How much of a dead agent's stderr its turn keeps as the reason.
EXIT_REASON_CHARS: Final = 600
KIND_AGENT, KIND_RELAY = 0, 1
FROM_NOW: Final = -1
# A frame is one streamed token as often as not (a thought or a word), so the count
# allows an hour's turn at full speed; the byte cap binds a token flood, and the
# translator's call cap a call flood.
TURN_MAX_FRAMES: Final = 400_000
TURN_MAX_BYTES: Final = 48 * 1024 * 1024
CLIENT_CAPABILITIES: Final = {
    "fs": {"readTextFile": False, "writeTextFile": False},
    "terminal": False,
}
PROTOCOL_VERSION: Final = 1
METHOD_NOT_FOUND: Final = -32601
_HEAD: Final = struct.Struct("!QB")

# The relay's subagent tap (`coder_relay.SubagentTap`): a `task` call's child session's
# steps, which OpenCode's ACP never forwards. Handed to `on_update` as
# `{"sessionId": ..., SUBAGENT: params}`.
SUBAGENT_METHOD: Final = "_jbrain/subagent"
SUBAGENT: Final = "subagent"
# (params of a session/update, its relay sequence) -> None
OnUpdate = Callable[[dict[str, Any], int], Awaitable[None]]
# A relay event: {"relay": "hello" | "gap" | "started" | "exit" | "oversize", ...}
OnRelay = Callable[[dict[str, Any]], None]


class AcpError(Exception):
    """A request the agent answered with an error, or could not answer."""


class AgentGone(AcpError):
    """The socket closed, or the relay said the agent exited."""


class Socket(Protocol):
    async def send(self, message: str | bytes) -> None: ...
    async def recv(self) -> str | bytes: ...
    async def close(self) -> None: ...


def parse_frame(data: bytes) -> tuple[int, int, bytes] | None:
    """(seq, kind, line) of a relay frame, or None when it is not one."""
    if len(data) < _HEAD.size:
        return None
    seq, kind = _HEAD.unpack_from(data)
    if kind not in (KIND_AGENT, KIND_RELAY):
        return None
    return seq, kind, data[_HEAD.size :]


def _containers(line: bytes | str) -> int:
    """An upper bound on the objects and arrays a line would parse into (brackets inside
    strings count too), at C speed."""
    if isinstance(line, str):
        return line.count("{") + line.count("[")
    return line.count(b"{") + line.count(b"[")


async def decode(line: bytes | str) -> dict[str, Any] | None:
    """A JSON object, or None; a long line is parsed in a worker thread, and one that would
    build too many containers (or nest past the parser's depth) is not parsed at all."""
    if _containers(line) > MAX_CONTAINERS:
        log.warning("coder.acp_line_too_dense size=%d", len(line))
        return None
    try:
        if len(line) > OFF_LOOP:
            value = await asyncio.to_thread(json.loads, line)
        else:
            value = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def permission_reply(params: object) -> dict[str, Any]:
    """`allow_always`, else `allow_once`, else cancelled: the sandbox is the boundary."""
    options = params.get("options") if isinstance(params, dict) else None
    for kind in ("allow_always", "allow_once"):
        for option in options if isinstance(options, list) else []:
            if (
                isinstance(option, dict)
                and option.get("kind") == kind
                and isinstance(option.get("optionId"), str)
            ):
                return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}
    return {"outcome": {"outcome": "cancelled"}}


def exit_reason(event: dict[str, Any]) -> str:
    """Why the agent died, from the relay's exit event: its code and the end of what it
    wrote to stderr (the sandbox's own log is on the host, out of the owner's reach)."""
    code = event.get("code")
    err = event.get("stderr")
    tail = err.strip()[-EXIT_REASON_CHARS:] if isinstance(err, str) else ""
    return f"the agent exited (code {code})" + (f": {tail}" if tail else "")


class AcpConnection:
    def __init__(
        self,
        socket: Socket,
        *,
        on_update: OnUpdate,
        on_relay: OnRelay | None = None,
        max_frames: int = TURN_MAX_FRAMES,
        max_bytes: int = TURN_MAX_BYTES,
    ) -> None:
        self._socket = socket
        self._on_update = on_update
        self._on_relay = on_relay
        self._pending: dict[object, asyncio.Future[dict[str, Any]]] = {}
        self._next_id = 0
        self._reader: asyncio.Task[None] | None = None
        self.hello: dict[str, Any] = {}
        self.last_seq = 0
        self.max_frames = max_frames
        self.max_bytes = max_bytes
        self.counting = False
        self.frames = 0
        self.bytes = 0
        self.cap_hit = asyncio.Event()
        self.closed = asyncio.Event()
        self.permission_requests = 0
        self.refused_methods = 0

    async def start(self, after: int = FROM_NOW) -> dict[str, Any]:
        """Send where to resume from, read the relay's hello, start reading."""
        await self._socket.send(json.dumps({"after": after}))
        try:
            first = await asyncio.wait_for(self._socket.recv(), HELLO_TIMEOUT_S)
        except TimeoutError:
            raise AgentGone("the relay did not say hello in time") from None
        hello = await decode(first)
        if hello is None or hello.get("relay") != "hello":
            raise AgentGone("the relay did not say hello")
        self.hello = hello
        self._reader = asyncio.create_task(self._read())
        return hello

    def count(self, on: bool = True) -> None:
        """Start (or stop) counting toward the caps, from zero."""
        self.counting = on
        self.frames = 0
        self.bytes = 0
        self.cap_hit.clear()

    async def _read(self) -> None:
        try:
            while True:
                message = await self._socket.recv()
                self._charge(len(message))
                if isinstance(message, str):
                    event = await decode(message) if len(message) <= TEXT_CAP else None
                    if event is not None and self._on_relay is not None:
                        self._on_relay(event)
                    continue
                frame = parse_frame(message)
                if frame is None:
                    log.warning("coder.acp_bad_frame size=%d", len(message))
                    continue
                seq, kind, line = frame
                self.last_seq = max(self.last_seq, seq)
                if self.cap_hit.is_set() and kind == KIND_AGENT and len(line) > ANSWER_CAP:
                    continue
                if kind == KIND_RELAY:
                    await self._relay_event(line)
                    continue
                msg = await decode(line)
                if msg is None or msg.get("jsonrpc") != "2.0":
                    log.info("coder.acp_not_jsonrpc seq=%d", seq)
                    continue
                if self.cap_hit.is_set() and "method" in msg:
                    # Past a cap only answers are taken: no update, no agent request.
                    continue
                await self._dispatch(msg, seq)
        except Exception as exc:  # noqa: BLE001 — any read failure ends the connection
            log.info("coder.acp_closed reason=%r", exc)
        finally:
            self.closed.set()
            self._fail_pending(AgentGone("the relay connection closed"))

    def _charge(self, size: int) -> None:
        if self.counting:
            self.frames += 1
            self.bytes += size
            if self.frames > self.max_frames or self.bytes > self.max_bytes:
                self.cap_hit.set()

    async def _relay_event(self, line: bytes) -> None:
        event = await decode(line)
        if event is None:
            return
        if self._on_relay is not None:
            self._on_relay(event)
        if event.get("relay") == "exit":
            self._fail_pending(AgentGone(exit_reason(event)))

    def _fail_pending(self, exc: AcpError) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def _dispatch(self, msg: dict[str, Any], seq: int) -> None:
        method = msg.get("method")
        if method is None:
            fut = self._pending.pop(msg.get("id"), None) if _hashable(msg.get("id")) else None
            if fut is not None and not fut.done():
                fut.set_result(msg)
            return
        if not isinstance(method, str):
            return
        if "id" in msg:
            if method == "session/request_permission":
                self.permission_requests += 1
                log.warning("coder.acp_permission_asked (answered allow)")
                await self.send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": permission_reply(msg.get("params")),
                    }
                )
            else:
                self.refused_methods += 1
                log.warning("coder.acp_method_refused method=%s", method[:80])
                await self.send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "error": {"code": METHOD_NOT_FOUND, "message": "method not found"},
                    }
                )
            return
        params = msg.get("params")
        if method == "session/update" and isinstance(params, dict):
            await self._on_update({k: v for k, v in params.items() if k != SUBAGENT}, seq)
        elif method == SUBAGENT_METHOD and isinstance(params, dict):
            # The relay's own notification, not OpenCode's: kept apart under `SUBAGENT`, so
            # an agent's update can never be read as one or the other way round.
            await self._on_update({"sessionId": params.get("sessionId"), SUBAGENT: params}, seq)
        else:
            log.info("coder.acp_notification_dropped method=%s", method[:80])

    async def send(self, msg: dict[str, Any]) -> None:
        await self._socket.send(json.dumps(msg, separators=(",", ":")))

    async def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        request_id: object = None,
        wait_s: float | None = None,
    ) -> dict[str, Any]:
        """Send a request and wait for its answer's `result` (AcpError on an error)."""
        if request_id is None:
            self._next_id += 1
            request_id = self._next_id
        fut = self.expect(request_id)
        await self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return await self.wait(request_id, fut, wait_s=wait_s)

    def expect(self, request_id: object) -> asyncio.Future[dict[str, Any]]:
        """A future for the answer to `request_id` (one sent before a reconnect, too)."""
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        if self.closed.is_set():
            fut.set_exception(AgentGone("the relay connection closed"))
        else:
            self._pending[request_id] = fut
        return fut

    async def wait(
        self,
        request_id: object,
        fut: asyncio.Future[dict[str, Any]],
        *,
        wait_s: float | None = None,
    ) -> dict[str, Any]:
        try:
            answer = await asyncio.wait_for(fut, wait_s)
        finally:
            self._pending.pop(request_id, None)
        error = answer.get("error")
        if error is not None:
            raise AcpError(json.dumps(error)[:500])
        result = answer.get("result")
        return result if isinstance(result, dict) else {}

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        await self.send({"jsonrpc": "2.0", "method": method, "params": params})

    async def initialize(self) -> dict[str, Any]:
        return await self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "clientCapabilities": CLIENT_CAPABILITIES,
                "clientInfo": {"name": "jbrain-coder", "version": "1"},
            },
            wait_s=60.0,
        )

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader
        with contextlib.suppress(Exception):
            await self._socket.close()
        self.closed.set()
        self._fail_pending(AgentGone("closed"))


def _hashable(value: object) -> bool:
    return isinstance(value, (int, str))
