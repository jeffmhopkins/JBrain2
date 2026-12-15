"""coder-relay's subagent tap (deploy/coder/relay/coder_relay.py): OpenCode's own event
stream read for a `task` call's child session, whose steps its ACP never forwards, and
those steps written into the replay buffer as `_jbrain/subagent` notifications.

The translation is driven with OpenCode's event shapes (`message.part.updated`,
`message.part.delta`, `message.updated`); the transport against a real loopback HTTP
server answering a chunked, then a plain, SSE stream, and a real agent process started
with the port the relay picked."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

RELAY_PY = (
    Path(__file__).resolve().parents[2]
    / "deploy"
    / "coder"
    / "relay"
    / "coder_relay.py"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("coder_relay_sub", RELAY_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["coder_relay_sub"] = module
    spec.loader.exec_module(module)
    return module


relay = _load()

ROOT = "ses_root"
CHILD = "ses_child"


def _task(
    session: str = ROOT, child: Any = CHILD, call: Any = "call_t"
) -> dict[str, Any]:
    state = {
        "status": "running",
        "input": {"subagent_type": "explore", "description": "Find it"},
        "metadata": {"sessionId": child},
    }
    part = {
        "id": f"prt_{session}",
        "sessionID": session,
        "type": "tool",
        "tool": "task",
        "callID": call,
        "state": state,
    }
    return {"type": "message.part.updated", "properties": {"part": part}}


def _tool(
    tool: str, status: str, state: dict[str, Any] | None = None
) -> dict[str, Any]:
    part = {
        "id": "prt_t",
        "sessionID": CHILD,
        "type": "tool",
        "tool": tool,
        "callID": "c1",
        "state": {"status": status, **(state or {})},
    }
    return {"type": "message.part.updated", "properties": {"part": part}}


def _part(part_id: str, kind: str, session: str = CHILD) -> dict[str, Any]:
    part = {"id": part_id, "sessionID": session, "type": kind}
    return {"type": "message.part.updated", "properties": {"part": part}}


def _assistant(msg: str = "msg_a", role: str = "assistant") -> dict[str, Any]:
    return {
        "type": "message.updated",
        "properties": {"info": {"id": msg, "role": role}},
    }


def _delta(part: str, text: Any, msg: str = "msg_a", **extra: Any) -> dict[str, Any]:
    props = {
        "sessionID": CHILD,
        "messageID": msg,
        "partID": part,
        "field": "text",
        "delta": text,
        **extra,
    }
    return {"type": "message.part.delta", "properties": props}


def _params(lines: list[bytes]) -> list[dict[str, Any]]:
    out = []
    for line in lines:
        msg = json.loads(line)
        assert msg["jsonrpc"] == "2.0" and msg["method"] == relay.SUBAGENT_METHOD
        out.append(msg["params"])
    return out


def test_a_task_child_is_announced_once_then_its_steps_forwarded() -> None:
    ev = relay.SubagentEvents()
    (started,) = _params(ev.handle(_task()))
    assert started == {
        "sessionId": ROOT,
        "toolCallId": "call_t",
        "child": CHILD,
        "update": {
            "sessionUpdate": "subagent_started",
            "agent": "explore",
            "title": "Find it",
            "depth": 1,
        },
    }
    assert ev.handle(_task()) == []
    assert ev.handle(_assistant()) == []
    ev.handle(_part("prt_r", "reasoning"))
    ev.handle(_part("prt_x", "text"))
    (thought,) = _params(ev.handle(_delta("prt_r", "hmm")))
    assert thought["update"] == {
        "sessionUpdate": "agent_thought_chunk",
        "content": {"type": "text", "text": "hmm"},
    }
    (said,) = _params(ev.handle(_delta("prt_x", "found")))
    assert said["update"]["sessionUpdate"] == "agent_message_chunk"
    assert ev.handle(_tool("bash", "running", {"input": {"command": "ls"}})) == []
    (step,) = _params(ev.handle(_tool("bash", "error", {"input": {"command": "ls"}})))
    assert step["update"] == {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "c1",
        "kind": "execute",
        "title": "ls",
        "status": "failed",
    }
    # Its next update (OpenCode re-sends a part) is not a second step.
    assert ev.handle(_tool("bash", "error")) == []


@pytest.mark.parametrize(
    ("tool", "state", "kind", "title"),
    [
        ("read", {"title": "a.py", "input": {"filePath": "b.py"}}, "read", "a.py"),
        ("grep", {"input": {"pattern": "x"}}, "search", "x"),
        ("custom_mcp", {"input": "not a dict"}, "other", "custom_mcp"),
    ],
)
def test_a_child_step_is_named_by_its_kind_and_what_it_touched(
    tool: str, state: dict[str, Any], kind: str, title: str
) -> None:
    ev = relay.SubagentEvents()
    ev.handle(_task())
    (step,) = _params(ev.handle(_tool(tool, "completed", state)))
    assert (step["update"]["kind"], step["update"]["title"]) == (kind, title)
    assert step["update"]["status"] == "completed"


def test_a_nested_child_reports_to_the_root_call() -> None:
    ev = relay.SubagentEvents()
    ev.handle(_task())
    (nested,) = _params(ev.handle(_task(session=CHILD, child="ses_grand", call="c2")))
    assert (nested["sessionId"], nested["toolCallId"]) == (ROOT, "call_t")
    assert nested["update"]["depth"] == 2


@pytest.mark.parametrize(
    "event",
    [
        "junk",
        {"type": "message.updated"},
        {"type": "message.updated", "properties": {"info": "x"}},
        {
            "type": "message.updated",
            "properties": {"info": {"role": "assistant", "id": 5}},
        },
        {"type": "message.part.updated", "properties": {"part": "x"}},
        {"type": "message.part.updated", "properties": {"part": {"id": 1}}},
        {"type": "session.status", "properties": {}},
        _task(child=None),
        _task(call=None),
    ],
)
def test_what_is_not_a_child_step_writes_nothing(event: Any) -> None:
    assert relay.SubagentEvents().handle(event) == []


def test_a_tool_part_without_state_or_name_writes_nothing() -> None:
    ev = relay.SubagentEvents()
    ev.handle(_task())
    bad = _tool("bash", "completed")
    bad["properties"]["part"]["state"] = "x"
    assert ev.handle(bad) == []
    bad = _tool("bash", "completed")
    bad["properties"]["part"]["callID"] = None
    assert ev.handle(bad) == []
    # A root session's own tools are OpenCode's ACP's to forward, not the tap's.
    root = _tool("bash", "completed")
    root["properties"]["part"]["sessionID"] = ROOT
    assert ev.handle(root) == []


def test_only_the_child_model_s_own_text_is_forwarded() -> None:
    ev = relay.SubagentEvents()
    ev.handle(_task())
    ev.handle(_assistant("msg_user", role="user"))
    ev.handle(_assistant())
    ev.handle(_part("prt_x", "text"))
    ev.handle(_part("prt_f", "file"))
    assert ev.handle(_delta("prt_x", "prompt", msg="msg_user")) == []
    assert ev.handle(_delta("prt_x", "x", field="other")) == []
    assert ev.handle(_delta("prt_unknown", "x")) == []
    assert ev.handle(_delta("prt_f", "x")) == []
    assert ev.handle(_delta("prt_x", "")) == []
    unknown = _delta("prt_x", "x")
    unknown["properties"]["sessionID"] = "ses_not_a_child"
    assert ev.handle(unknown) == []
    (cut,) = _params(ev.handle(_delta("prt_x", "y" * (relay.TAP_TEXT + 5))))
    assert len(cut["update"]["content"]["text"]) == relay.TAP_TEXT


def test_the_tap_s_memory_is_bounded() -> None:
    ev = relay.SubagentEvents()
    for i in range(relay.TAP_MEMORY + 10):
        ev.handle(_part(f"prt_{i}", "text"))
    assert len(ev.parts) == relay.TAP_MEMORY
    assert ("ses_child", "prt_0") not in ev.parts


def test_sse_data_joins_an_event_s_data_lines() -> None:
    assert relay.sse_data(b'event: x\ndata: {"a":\ndata:1}\r') == b'{"a":\n1}'
    assert relay.sse_data(b": comment") is None


# --- the transport ----------------------------------------------------------------


def _sse(payload: object) -> bytes:
    return (
        b"data: "
        + json.dumps({"directory": "/w", "payload": payload}).encode()
        + b"\n\n"
    )


async def _serve(answers: list[bytes]) -> tuple[asyncio.Server, list[bytes]]:
    """A loopback server: each connection gets the next answer, then is closed."""
    heads: list[bytes] = []

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        heads.append(await reader.readuntil(b"\r\n\r\n"))
        if answers:
            writer.write(answers.pop(0))
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, heads


def _chunked(body: bytes) -> bytes:
    out = b""
    for i in range(0, len(body), 7):
        piece = body[i : i + 7]
        out += f"{len(piece):x};ext\r\n".encode() + piece + b"\r\n"
    return out + b"0\r\n\r\n"


async def _until(check: Any, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not check():
        assert asyncio.get_running_loop().time() < deadline
        await asyncio.sleep(0.01)


async def test_the_tap_reads_chunked_and_plain_streams_and_reconnects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(relay, "TAP_RETRY_S", 0.01)
    body = _sse(_task())
    body += b"data: not json\n\n" + b": keepalive\n\n" + _sse("not an event")
    chunked = (
        b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n" + _chunked(body)
    )
    plain = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n" + _sse(
        _tool("read", "completed", {"title": "a.py"})
    )
    refused = b"HTTP/1.1 401 Unauthorized\r\n\r\n"
    server, heads = await _serve([refused, chunked, plain])
    port = server.sockets[0].getsockname()[1]
    buffer = relay.ReplayBuffer(1 << 20)
    tap = relay.SubagentTap(port, buffer)
    tap.start()
    await _until(lambda: buffer.next_seq == 3)
    await tap.stop()
    server.close()
    await server.wait_closed()
    assert heads[0].startswith(b"GET /global/event HTTP/1.1\r\n")
    kinds = [
        json.loads(line)["params"]["update"]["sessionUpdate"]
        for _, _, line in buffer.since(0)
    ]
    assert kinds == ["subagent_started", "tool_call_update"]
    assert {kind for _, kind, _ in buffer.since(0)} == {relay.KIND_AGENT}


async def test_an_event_over_its_limit_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(relay, "TAP_RETRY_S", 0.01)
    monkeypatch.setattr(relay, "TAP_EVENT_LIMIT", 64)
    head = b"HTTP/1.1 200 OK\r\n\r\n"
    server, heads = await _serve([head + b"data: " + b"x" * 200, head + b"y" * 200])
    port = server.sockets[0].getsockname()[1]
    tap = relay.SubagentTap(port, relay.ReplayBuffer(1 << 20))
    tap.start()
    await _until(lambda: len(heads) >= 3)
    await tap.stop()
    server.close()
    await server.wait_closed()
    assert tap.buffer.next_seq == 1


async def test_a_head_over_its_limit_or_a_long_line_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reader = asyncio.StreamReader()
    reader.feed_data(
        b"HTTP/1.1 200 OK\r\nX: " + b"a" * relay.TAP_HEAD_LIMIT + b"\r\n\r\n"
    )
    with pytest.raises(ValueError, match="head"):
        await relay._read_head(reader)
    reader = asyncio.StreamReader()
    reader.feed_data(b"HTTP/1.1 200 OK\r\n: no name\r\n\r\n")
    assert await relay._read_head(reader) == {}
    # A line the reader cannot hold is logged and the stream read again.
    monkeypatch.setattr(relay, "TAP_RETRY_S", 0.01)
    tap = relay.SubagentTap(1, relay.ReplayBuffer(1 << 20))
    calls = 0

    async def overrun() -> None:
        nonlocal calls
        calls += 1
        raise asyncio.LimitOverrunError("long", 0)

    monkeypatch.setattr(tap, "_read_once", overrun)
    tap.start()
    await _until(lambda: calls >= 2)
    await tap.stop()


async def test_a_stopped_tap_that_never_started_stops() -> None:
    await relay.SubagentTap(1, relay.ReplayBuffer(16)).stop()


def test_a_free_loopback_port_is_named() -> None:
    assert 0 < relay.free_loopback_port() < 65536


# An agent that writes the argv it was started with, then waits on stdin.
ARGV_AGENT = r"""
import json, sys
print(json.dumps({"argv": sys.argv[1:]}), flush=True)
for _ in sys.stdin:
    pass
"""


async def test_the_agent_is_started_with_the_tap_s_port(tmp_path: Path) -> None:
    agent_py = tmp_path / "agent.py"
    agent_py.write_text(ARGV_AGENT)
    home = tmp_path / "home"
    home.mkdir()
    config = relay.Config(
        home=str(home),
        work_dir=str(home / "work"),
        acp=(sys.executable, str(agent_py)),
        subagent_tap=True,
    )
    agent = relay.Agent(config)
    await agent.ensure()
    await _until(lambda: agent.buffer.next_seq >= 3)
    argv = json.loads(agent.buffer.since(1)[0][2])["argv"]
    assert argv[0] == "--port" and argv[2:] == ["--hostname", "127.0.0.1"]
    assert agent.tap is not None and agent.tap.port == int(argv[1])
    first = agent.tap
    # The agent dying on its own leaves its tap; the next start replaces it.
    assert agent.proc is not None and agent.pump is not None
    agent.proc.kill()
    await agent.pump
    await agent.ensure()
    assert agent.tap is not None and agent.tap is not first
    assert first.task is not None and first.task.done()
    await agent.stop()
    assert agent.tap is None


def test_a_resumed_task_maps_its_child_to_the_new_call() -> None:
    ev = relay.SubagentEvents()
    ev.handle(_task())
    (again,) = _params(ev.handle(_task(call="call_again")))
    assert again["toolCallId"] == "call_again" and again["update"]["depth"] == 1
    ev.handle(_part("prt_x", "text"))
    ev.handle(_assistant())
    (said,) = _params(ev.handle(_delta("prt_x", "hi")))
    assert said["toolCallId"] == "call_again"


def test_a_delta_naming_its_part_or_message_oddly_writes_nothing() -> None:
    ev = relay.SubagentEvents()
    ev.handle(_task())
    assert ev.handle(_delta(["prt_x"], "x")) == []  # type: ignore[arg-type]
    assert ev.handle(_delta("prt_x", "x", msg={"a": 1})) == []  # type: ignore[arg-type]


async def test_an_unexpected_failure_keeps_the_tap_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(relay, "TAP_RETRY_S", 0.01)
    tap = relay.SubagentTap(1, relay.ReplayBuffer(1 << 20))
    calls = 0

    async def broken() -> None:
        nonlocal calls
        calls += 1
        raise TypeError("bug")

    monkeypatch.setattr(tap, "_read_once", broken)
    tap.start()
    await _until(lambda: calls >= 2)
    await tap.stop()


async def test_a_chunk_over_the_event_limit_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(relay, "TAP_EVENT_LIMIT", 16)
    reader = asyncio.StreamReader()
    reader.feed_data(b"ff\r\n")
    with pytest.raises(ValueError, match="chunk"):
        async for _ in relay._body(reader, True):
            pass


async def test_a_crlf_split_across_reads_still_ends_an_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(relay, "TAP_RETRY_S", 0.01)
    event = _sse(_task()).replace(b"\n", b"\r\n")
    # Chunks of 7 bytes split the event's CRLFs at every offset somewhere.
    answer = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + _chunked(
        event + event[:-1]
    )
    server, _ = await _serve([answer])
    port = server.sockets[0].getsockname()[1]
    buffer = relay.ReplayBuffer(1 << 20)
    tap = relay.SubagentTap(port, buffer)
    tap.start()
    await _until(lambda: buffer.next_seq == 2)
    await tap.stop()
    server.close()
    await server.wait_closed()
