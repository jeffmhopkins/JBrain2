"""The relay's `POST /desktop` (docs/plans/JERV_DESKTOP_PLAN.md D1): one desktop MCP
tool for the api, run by starting the in-sandbox MCP server for that call."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
RELAY_PY = ROOT / "deploy" / "coder" / "relay" / "coder_relay.py"
MCP_PY = ROOT / "deploy" / "coder" / "desktop" / "desktop_mcp.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("coder_relay_desktop_call", RELAY_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["coder_relay_desktop_call"] = module
    spec.loader.exec_module(module)
    return module


relay = _load()

# A stand-in MCP server: answers tools/call with what MODE says.
FAKE = r"""
import json, sys, time
mode = sys.argv[1]
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("id") == 1:
        print(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}), flush=True)
    if msg.get("id") != 2:
        continue
    if mode == "ok":
        p = msg["params"]
        text = {"type": "text", "text": json.dumps(p)}
        result = {"content": [text], "isError": False}
        print("not json", flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": 2, "result": result}), flush=True)
    elif mode == "error":
        err = {"code": -32602, "message": "unknown tool: x"}
        print(json.dumps({"jsonrpc": "2.0", "id": 2, "error": err}), flush=True)
    elif mode == "hang":
        time.sleep(60)
    elif mode == "huge":
        print("x" * (5 * 1024 * 1024), flush=True)
    elif mode == "silent":
        pass
"""


def make_config(tmp_path: Path, mode: str | None, **overrides: Any) -> Any:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    launcher = tmp_path / "launcher.py"
    launcher.write_text("import time\ntime.sleep(60)\n")
    fake = tmp_path / "fake_mcp.py"
    fake.write_text(FAKE)
    mcp = (sys.executable, str(fake), mode) if mode else (sys.executable, str(MCP_PY))
    base: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": 0,
        "home": str(home),
        "work_dir": str(home / "work"),
        "shell": ("cat",),
        "acp": (sys.executable, "-c", "import sys; sys.stdin.read()"),
        "desktop": (sys.executable, str(launcher)),
        "desktop_mcp": mcp,
        "apt_restore": str(tmp_path / "no-apt-restore"),
    }
    base.update(overrides)
    return relay.Config(**base)


async def started(config: Any) -> Any:
    r = relay.Relay(config)
    await r.start()
    return r


@pytest.fixture
async def ok_relay(tmp_path: Path) -> AsyncIterator[Any]:
    r = await started(make_config(tmp_path, "ok"))
    yield r
    await r.close()


async def raw_request(port: int, data: bytes) -> tuple[int, dict[str, Any]]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    await writer.drain()
    resp = await reader.read()
    writer.close()
    head, _, body = resp.partition(b"\r\n\r\n")
    return int(head.split(b" ")[1]), json.loads(body) if body else {}


async def post(port: int, body: Any) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode()
    head = b"POST /desktop HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(data)
    return await raw_request(port, head + data)


async def test_a_call_answers_the_servers_result(ok_relay: Any) -> None:
    args = {"x": 3, "y": 4}
    status, body = await post(ok_relay.port, {"tool": "click", "arguments": args})
    assert status == 200
    assert body["isError"] is False
    assert json.loads(body["content"][0]["text"]) == {
        "name": "click",
        "arguments": args,
    }


async def test_arguments_default_to_none(ok_relay: Any) -> None:
    status, body = await post(ok_relay.port, {"tool": "screenshot"})
    assert status == 200
    assert json.loads(body["content"][0]["text"])["arguments"] == {}


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ([], "body must be an object"),
        ({"tool": "click", "extra": 1}, "unknown field extra"),
        ({"tool": "rm"}, "tool must be one of"),
        ({"tool": 5}, "tool must be one of"),
        ({"tool": "click", "arguments": [1]}, "arguments must be an object"),
    ],
)
async def test_a_bad_body_is_a_400(ok_relay: Any, body: Any, detail: str) -> None:
    status, answer = await post(ok_relay.port, body)
    assert status == 400
    assert detail in answer["detail"]


async def test_the_body_must_be_json_with_a_length(ok_relay: Any) -> None:
    head = b"POST /desktop HTTP/1.1\r\nContent-Length: 3\r\n\r\nnop"
    assert (await raw_request(ok_relay.port, head))[0] == 400
    chunked = b"POST /desktop HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n"
    assert (await raw_request(ok_relay.port, chunked))[0] == 400
    big = b"POST /desktop HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % (
        relay.BODY_LIMIT + 1
    )
    assert (await raw_request(ok_relay.port, big))[0] == 413


async def test_desktop_is_not_found_without_the_desktop(tmp_path: Path) -> None:
    r = await started(make_config(tmp_path, "ok", desktop=()))
    try:
        assert (await post(r.port, {"tool": "screenshot"}))[0] == 404
    finally:
        await r.close()


async def test_one_call_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "DESKTOP_CALL_S", 2.0)
    r = await started(make_config(tmp_path, "hang"))
    try:
        first = asyncio.create_task(post(r.port, {"tool": "screenshot"}))
        for _ in range(100):
            if r.desktop_busy:
                break
            await asyncio.sleep(0.02)
        assert (await post(r.port, {"tool": "screenshot"}))[0] == 409
        assert (await first)[0] == 504
        assert r.desktop_busy is False
    finally:
        await r.close()


@pytest.mark.parametrize(
    ("mode", "status", "detail"),
    [
        ("error", 502, "the desktop refused the call: unknown tool: x"),
        ("huge", 502, "too big"),
        ("silent", 502, "ended without answering"),
    ],
)
async def test_a_bad_server_is_a_502(
    tmp_path: Path, mode: str, status: int, detail: str
) -> None:
    r = await started(make_config(tmp_path, mode))
    try:
        got, body = await post(r.port, {"tool": "screenshot"})
        assert got == status
        assert detail in body["detail"]
    finally:
        await r.close()


async def test_a_server_that_cannot_start_is_a_500(tmp_path: Path) -> None:
    r = await started(
        make_config(tmp_path, None, desktop_mcp=(str(tmp_path / "missing"),))
    )
    try:
        status, body = await post(r.port, {"tool": "screenshot"})
        assert status == 500
        assert "failed to start" in body["detail"]
    finally:
        await r.close()


async def test_the_real_server_validates_and_reports_tool_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real MCP server: a bad point is its validation error, and a valid click with
    # no xdotool on the PATH is its tool error: each a result the api reads.
    monkeypatch.setenv("PATH", str(tmp_path))
    r = await started(make_config(tmp_path, None))
    try:
        status, body = await post(
            r.port, {"tool": "click", "arguments": {"x": -1, "y": 2}}
        )
        assert status == 200 and body["isError"] is True
        status, body = await post(
            r.port, {"tool": "click", "arguments": {"x": 1, "y": 2}}
        )
        assert status == 200 and body["isError"] is True
        assert "xdotool" in body["content"][0]["text"]
    finally:
        await r.close()
