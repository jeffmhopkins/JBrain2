"""The api's ACP client over a Coder session's relay (CODER_SESSIONS_PLAN §3 step 7, §5 C3): a
security path at 100%. The far end is hostile: the client advertises no file-system or
terminal capability, answers a permission request `allow`, refuses every other request
method, drops other notifications, ignores what is not a relay frame or JSON-RPC 2.0, and
holds a turn to its frame and byte caps."""

from __future__ import annotations

import asyncio
import json
import struct
from typing import Any

import pytest

from jbrain.coder import acp_client as ac
from jbrain.coder.acp_client import AcpConnection, AcpError, AgentGone


def frame(seq: int, msg: Any, kind: int = ac.KIND_AGENT) -> bytes:
    body = msg if isinstance(msg, bytes) else json.dumps(msg).encode()
    return struct.pack("!QB", seq, kind) + body


class FakeSocket:
    def __init__(self, hello: Any = None) -> None:
        self.sent: list[Any] = []
        self.inbox: asyncio.Queue[Any] = asyncio.Queue()
        self.closed = False
        self.hello = (
            {"relay": "hello", "first": 1, "next": 1, "agent": 1} if hello is None else hello
        )
        self.close_raises = False

    async def send(self, message: str | bytes) -> None:
        if self.closed:
            raise ConnectionError("closed")
        data = json.loads(message)
        self.sent.append(data)
        if "after" in data:
            await self.inbox.put(
                json.dumps(self.hello) if isinstance(self.hello, dict) else self.hello
            )

    async def recv(self) -> str | bytes:
        item = await self.inbox.get()
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self) -> None:
        self.closed = True
        if self.close_raises:
            raise RuntimeError("close failed")

    def push(self, item: Any) -> None:
        self.inbox.put_nowait(item)


async def _open(**kw: Any) -> tuple[AcpConnection, FakeSocket, list[Any], list[Any]]:
    sock = FakeSocket()
    updates: list[Any] = []
    relays: list[Any] = []

    async def on_update(params: dict[str, Any], seq: int) -> None:
        updates.append((params, seq))

    conn = AcpConnection(sock, on_update=on_update, on_relay=relays.append, **kw)
    hello = await conn.start(5)
    assert hello["relay"] == "hello" and sock.sent == [{"after": 5}]
    return conn, sock, updates, relays


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def test_parse_frame() -> None:
    assert ac.parse_frame(b"short") is None
    assert ac.parse_frame(struct.pack("!QB", 1, 9) + b"x") is None
    assert ac.parse_frame(frame(3, {"a": 1})) == (3, 0, b'{"a": 1}')


async def test_decode_parses_long_lines_off_the_loop() -> None:
    assert await ac.decode("[1]") is None
    assert await ac.decode("{bad") is None
    big = json.dumps({"x": "y" * (ac.OFF_LOOP + 10)})
    assert (await ac.decode(big))["x"].startswith("yyy")  # type: ignore[index]


@pytest.mark.parametrize(
    ("params", "reply"),
    [
        (
            {
                "options": [
                    {"kind": "allow_once", "optionId": "o1"},
                    {"kind": "allow_always", "optionId": "o2"},
                ]
            },
            {"outcome": {"outcome": "selected", "optionId": "o2"}},
        ),
        (
            {
                "options": [
                    {"kind": "reject_once", "optionId": "r"},
                    {"kind": "allow_once", "optionId": "o1"},
                ]
            },
            {"outcome": {"outcome": "selected", "optionId": "o1"}},
        ),
        (
            {"options": [{"kind": "allow_once", "optionId": 5}, "x"]},
            {"outcome": {"outcome": "cancelled"}},
        ),
        ({"options": "x"}, {"outcome": {"outcome": "cancelled"}}),
        (None, {"outcome": {"outcome": "cancelled"}}),
    ],
)
def test_permission_reply(params: Any, reply: Any) -> None:
    assert ac.permission_reply(params) == reply


async def test_a_relay_that_does_not_say_hello() -> None:
    for hello in ("[1]", {"relay": "other"}):
        sock = FakeSocket(hello=hello)

        async def on_update(_p: dict[str, Any], _s: int) -> None: ...

        with pytest.raises(AgentGone):
            await AcpConnection(sock, on_update=on_update).start()


async def test_requests_answers_and_errors() -> None:
    conn, sock, _, _ = await _open()
    task = asyncio.create_task(conn.request("session/new", {"cwd": "/w"}))
    await _settle()
    sent = sock.sent[-1]
    assert sent["method"] == "session/new" and sent["jsonrpc"] == "2.0"
    sock.push(frame(1, {"jsonrpc": "2.0", "id": sent["id"], "result": {"sessionId": "s1"}}))
    assert await task == {"sessionId": "s1"}
    assert conn.last_seq == 1

    task = asyncio.create_task(conn.request("x", {}, request_id="fixed"))
    await _settle()
    sock.push(frame(2, {"jsonrpc": "2.0", "id": "fixed", "error": {"code": 1, "message": "no"}}))
    with pytest.raises(AcpError, match="no"):
        await task

    task = asyncio.create_task(conn.request("y", {}))
    await _settle()
    sock.push(frame(3, {"jsonrpc": "2.0", "id": sock.sent[-1]["id"], "result": "scalar"}))
    assert await task == {}

    with pytest.raises(TimeoutError):
        await conn.request("z", {}, wait_s=0.01)
    await conn.close()


async def test_initialize_advertises_no_fs_and_no_terminal() -> None:
    conn, sock, _, _ = await _open()
    task = asyncio.create_task(conn.initialize())
    await _settle()
    init = sock.sent[-1]
    assert init["params"]["clientCapabilities"] == {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
    }
    sock.push(frame(1, {"jsonrpc": "2.0", "id": init["id"], "result": {"protocolVersion": 1}}))
    assert await task == {"protocolVersion": 1}
    await conn.close()


async def test_agent_requests_permission_allowed_others_refused() -> None:
    conn, sock, updates, _ = await _open()
    perm = {
        "jsonrpc": "2.0",
        "id": 70,
        "method": "session/request_permission",
        "params": {"options": [{"kind": "allow_once", "optionId": "ok"}]},
    }
    sock.push(frame(1, perm))
    sock.push(frame(2, {"jsonrpc": "2.0", "id": 71, "method": "fs/read_text_file", "params": {}}))
    sock.push(frame(3, {"jsonrpc": "2.0", "id": 72, "method": "terminal/create"}))
    sock.push(frame(4, {"jsonrpc": "2.0", "method": "session/update", "params": {"u": 1}}))
    sock.push(frame(5, {"jsonrpc": "2.0", "method": "session/update", "params": "junk"}))
    sock.push(frame(6, {"jsonrpc": "2.0", "method": "other/note", "params": {}}))
    sock.push(frame(7, {"jsonrpc": "2.0", "method": 5}))
    sock.push(frame(8, {"jsonrpc": "2.0", "id": 999, "result": {}}))
    sock.push(frame(9, {"jsonrpc": "2.0", "id": [1], "result": {}}))
    await _settle()
    replies = {m["id"]: m for m in sock.sent if "id" in m}
    assert replies[70]["result"] == {"outcome": {"outcome": "selected", "optionId": "ok"}}
    assert replies[71]["error"]["code"] == ac.METHOD_NOT_FOUND
    assert replies[72]["error"]["code"] == ac.METHOD_NOT_FOUND
    assert conn.permission_requests == 1 and conn.refused_methods == 2
    assert updates == [({"u": 1}, 4)]
    await conn.close()


async def test_the_relay_s_subagent_notifications_are_kept_apart() -> None:
    conn, sock, updates, _ = await _open()
    sub = {"sessionId": "ses_r", "toolCallId": "c", "child": "ses_c", "update": {}}
    sock.push(frame(1, {"jsonrpc": "2.0", "method": ac.SUBAGENT_METHOD, "params": sub}))
    sock.push(frame(2, {"jsonrpc": "2.0", "method": ac.SUBAGENT_METHOD, "params": "junk"}))
    # An agent's update can never pass itself off as the relay's.
    forged = {"sessionId": "ses_r", ac.SUBAGENT: sub, "update": {"u": 1}}
    sock.push(frame(3, {"jsonrpc": "2.0", "method": "session/update", "params": forged}))
    await _settle()
    assert updates == [
        ({"sessionId": "ses_r", ac.SUBAGENT: sub}, 1),
        ({"sessionId": "ses_r", "update": {"u": 1}}, 3),
    ]
    await conn.close()


async def test_what_is_not_a_frame_or_json_rpc_is_ignored() -> None:
    conn, sock, updates, relays = await _open()
    sock.push(json.dumps({"relay": "gap", "lost": 3}))
    sock.push("not json")
    sock.push(b"tiny")
    sock.push(frame(1, b"{bad json"))
    sock.push(frame(2, {"jsonrpc": "1.0", "method": "session/update", "params": {}}))
    sock.push(frame(3, {"relay": "started", "generation": 2}, ac.KIND_RELAY))
    sock.push(frame(4, b"not json", ac.KIND_RELAY))
    await _settle()
    assert updates == []
    assert relays == [{"relay": "gap", "lost": 3}, {"relay": "started", "generation": 2}]
    assert conn.last_seq == 4 and not conn.closed.is_set()
    await conn.close()


async def test_an_agent_exit_fails_what_is_pending() -> None:
    conn, sock, _, relays = await _open()
    fut = conn.expect("prompt-9")
    sock.push(frame(1, {"relay": "exit", "code": 1}, ac.KIND_RELAY))
    with pytest.raises(AgentGone, match="exited"):
        await conn.wait("prompt-9", fut)
    assert relays == [{"relay": "exit", "code": 1}]
    await conn.close()


async def test_a_closed_socket_ends_the_connection() -> None:
    conn, sock, _, _ = await _open()
    fut = conn.expect(1)
    sock.push(ConnectionError("gone"))
    await _settle()
    assert conn.closed.is_set()
    with pytest.raises(AgentGone):
        await fut
    # Expecting after the close fails at once.
    late = conn.expect(2)
    with pytest.raises(AgentGone):
        await late
    sock.close_raises = True
    await conn.close()


async def test_the_caps_stop_dispatch() -> None:
    conn, sock, updates, _ = await _open(max_frames=2, max_bytes=10_000)
    update = {"jsonrpc": "2.0", "method": "session/update", "params": {"n": 1}}
    for seq in range(1, 4):
        sock.push(frame(seq, update))
    await _settle()
    # Not counting yet: all three dispatched.
    assert len(updates) == 3 and not conn.cap_hit.is_set()
    conn.count()
    for seq in range(4, 8):
        sock.push(frame(seq, update))
    await _settle()
    assert conn.cap_hit.is_set() and len(updates) == 5
    conn.count()
    assert not conn.cap_hit.is_set() and conn.frames == 0
    sock.push(
        frame(8, {"jsonrpc": "2.0", "method": "session/update", "params": {"x": "y" * 20_000}})
    )
    await _settle()
    assert conn.cap_hit.is_set() and conn.bytes > 10_000
    conn.count(False)
    assert not conn.counting
    await conn.close()


async def test_notify_and_close_without_start() -> None:
    sock = FakeSocket()

    async def on_update(_p: dict[str, Any], _s: int) -> None: ...

    conn = AcpConnection(sock, on_update=on_update)
    await conn.notify("session/cancel", {"sessionId": "s"})
    assert sock.sent == [
        {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": "s"}}
    ]
    await conn.close()
    assert sock.closed and conn.closed.is_set()


async def test_an_answer_to_a_settled_future_is_dropped() -> None:
    conn, sock, _, _ = await _open()
    fut = conn.expect("p")
    fut.cancel()
    sock.push(frame(1, {"jsonrpc": "2.0", "id": "p", "result": {}}))
    await _settle()
    assert not conn.closed.is_set()
    await conn.close()


async def test_past_a_cap_answers_and_the_exit_still_arrive() -> None:
    # A cancel after a cap must be answered, not waited out, and an exit must fail it.
    conn, sock, updates, relays = await _open(max_frames=1)
    conn.count()
    update = {"jsonrpc": "2.0", "method": "session/update", "params": {"n": 1}}
    sock.push(frame(1, update))
    sock.push(frame(2, update))
    await _settle()
    assert conn.cap_hit.is_set() and len(updates) == 1
    fut = conn.expect("prompt-1")
    sock.push(frame(3, update))
    sock.push(frame(4, {"jsonrpc": "2.0", "id": 7, "method": "session/request_permission"}))
    sock.push(frame(5, {"jsonrpc": "2.0", "id": "prompt-1", "result": {"stopReason": "x"}}))
    assert await asyncio.wait_for(conn.wait("prompt-1", fut), 1) == {"stopReason": "x"}
    # No update and no agent request past the cap: nothing was answered for id 7.
    assert len(updates) == 1 and conn.permission_requests == 0
    # A long agent line past a cap is not even parsed; the relay's exit still lands.
    other = conn.expect("prompt-2")
    sock.push(frame(6, {"jsonrpc": "2.0", "id": "prompt-2", "pad": "p" * ac.ANSWER_CAP}))
    sock.push(frame(7, {"relay": "exit", "code": 0}, ac.KIND_RELAY))
    with pytest.raises(AgentGone, match="exited"):
        await asyncio.wait_for(conn.wait("prompt-2", other), 1)
    assert relays[-1] == {"relay": "exit", "code": 0}
    await conn.close()


async def test_text_frames_count_toward_the_caps() -> None:
    conn, sock, _, relays = await _open(max_frames=3)
    conn.count()
    for _ in range(4):
        sock.push(json.dumps({"relay": "gap", "first": 2}))
    await _settle()
    assert conn.cap_hit.is_set() and conn.frames == 4
    # One over the text cap is counted but never parsed.
    sock.push(json.dumps({"relay": "gap", "pad": "p" * ac.TEXT_CAP}))
    await _settle()
    assert conn.frames == 5 and len(relays) == 4
    await conn.close()


async def test_a_relay_that_never_says_hello_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ac, "HELLO_TIMEOUT_S", 0.05)

    class Silent(FakeSocket):
        async def send(self, message: str | bytes) -> None:
            self.sent.append(json.loads(message))

    async def on_update(_p: dict[str, Any], _s: int) -> None: ...

    conn = AcpConnection(Silent(), on_update=on_update)
    with pytest.raises(AgentGone, match="in time"):
        await conn.start()


async def test_a_dense_or_deep_line_is_not_parsed() -> None:
    dense = "[" + ",".join(["{}"] * (ac.MAX_CONTAINERS + 1)) + "]"
    assert await ac.decode(dense) is None
    assert await ac.decode(dense.encode()) is None
    deep = '{"a":' * 50_000 + "1" + "}" * 50_000
    assert ac.MAX_CONTAINERS >= 50_000 and await ac.decode(deep) is None
    assert await ac.decode('{"ok": [1, {"x": 2}]}') == {"ok": [1, {"x": 2}]}


def test_the_socket_queue_is_small() -> None:
    # At most this many 8 MiB frames wait unread in the WebSocket's buffer.
    assert ac.MAX_QUEUE <= 4


def test_an_exit_reason_carries_the_code_and_the_end_of_stderr() -> None:
    assert ac.exit_reason({"relay": "exit", "code": 1}) == "the agent exited (code 1)"
    long = "x" * 5000 + "boom\n"
    reason = ac.exit_reason({"relay": "exit", "code": 2, "stderr": long})
    assert reason.endswith("boom")
    assert len(reason) == len("the agent exited (code 2): ") + ac.EXIT_REASON_CHARS
