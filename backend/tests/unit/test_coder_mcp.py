"""`/api/coder/mcp` (CODER_SESSIONS_PLAN C1, C3): behind the same fences as the model route,
it serves the tool list verbatim from `mcp_tools.json` (the file the recorder serves
OpenCode) and runs a call only after the session's network mode (C2b) has had its say: Off
refuses both tools, Code refuses `web_search` and every `web_fetch` off the session's host
list. With no web tools wired (this app), an allowed call answers "not available"; the
tools themselves are `test_coder_web_tools.py`."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.coder import mcp_route, netmode
from jbrain.coder.registry import CoderRegistry, CoderSession

TOKEN = "A" * 43
AUTH = {"Authorization": f"Bearer {TOKEN}"}
URL = "/api/coder/mcp"


def _client(
    host: str = "10.230.0.40", mode: str = "web", extra: tuple[str, ...] = ()
) -> tuple[TestClient, CoderSession]:
    app = FastAPI()
    app.include_router(mcp_route.router, prefix="/api")
    app.state.settings = SimpleNamespace()
    reg = CoderRegistry()
    session = CoderSession(sid="abcdefghijk", model="m", network_mode=mode, extra_hosts=extra)
    reg.register(TOKEN, session)
    app.state.coder_registry = reg
    return TestClient(app, client=(host, 1)), session


def _rpc(method: str, msg_id: object = 1, **params: object) -> dict[str, object]:
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}


def test_fences() -> None:
    client, _ = _client("10.230.0.1")
    assert client.post(URL, json=_rpc("ping"), headers=AUTH).status_code == 403
    assert client.get(URL, headers=AUTH).status_code == 403
    client, _ = _client()
    assert client.post(URL, json=_rpc("ping")).status_code == 401
    assert client.get(URL).status_code == 401


def test_initialize_echoes_the_clients_protocol_version() -> None:
    client, _ = _client()
    r = client.post(URL, json=_rpc("initialize", protocolVersion="2025-03-26"), headers=AUTH)
    result = r.json()["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    bare = {"jsonrpc": "2.0", "id": 2, "method": "initialize"}
    assert client.post(URL, json=bare, headers=AUTH).json()["result"]["protocolVersion"] == (
        mcp_route.PROTOCOL_VERSION
    )


def test_tools_list_is_the_shared_file_verbatim() -> None:
    client, _ = _client()
    tools = client.post(URL, json=_rpc("tools/list"), headers=AUTH).json()["result"]["tools"]
    shared = json.loads(mcp_route.TOOLS_FILE.read_text())["tools"]
    assert tools == shared
    assert [t["name"] for t in tools] == ["web_search", "web_fetch", "ask"]


def test_a_call_with_no_tools_wired_is_unavailable() -> None:
    client, session = _client()
    r = client.post(URL, json=_rpc("tools/call", name="web_search", arguments={}), headers=AUTH)
    result = r.json()["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == mcp_route.UNAVAILABLE
    assert session.stats.mcp_calls == 1


def test_notifications_ping_and_errors() -> None:
    client, _ = _client()
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    r = client.post(URL, json=note, headers=AUTH)
    assert r.status_code == 202 and r.content == b""
    assert client.post(URL, json=_rpc("ping"), headers=AUTH).json()["result"] == {}
    assert client.post(URL, json=_rpc("nope"), headers=AUTH).json()["error"]["code"] == -32601
    bad = {"jsonrpc": "1.0", "id": 3, "method": "ping"}
    assert client.post(URL, json=bad, headers=AUTH).json()["error"]["code"] == -32600
    # Batches and oversize bodies are refused before any dispatch.
    assert client.post(URL, json=[_rpc("ping")], headers=AUTH).status_code == 400
    big = {"Content-Length": str(300 * 1024), **AUTH}
    assert client.post(URL, content=b"{}", headers=big).status_code == 413


def test_get_offers_no_stream() -> None:
    client, _ = _client()
    r = client.get(URL, headers=AUTH)
    assert r.status_code == 405 and r.headers["allow"] == "POST"


def test_a_malformed_tools_file_lists_nothing(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    path.write_text("[]")
    assert mcp_route.mcp_tools(path) == []


# --- network modes (C2b) ----------------------------------------------------------------------


def _call(client: TestClient, tool: str, **arguments: object) -> str:
    body = _rpc("tools/call", name=tool, arguments=arguments)
    result = client.post(URL, json=body, headers=AUTH).json()["result"]
    assert result["isError"] is True
    return str(result["content"][0]["text"])


def test_off_refuses_both_tools() -> None:
    client, session = _client(mode="off")
    assert "network is Off" in _call(client, "web_search", query="x")
    assert "network is Off" in _call(client, "web_fetch", url="https://github.com/")
    assert session.stats.mcp_calls == 2


def test_a_session_whose_mode_was_never_read_is_off() -> None:
    assert CoderSession(sid="abcdefghijk", model="m").network_mode == "off"


def test_code_refuses_search_and_fetches_only_its_hosts() -> None:
    client, _ = _client(mode="code", extra=(".example.org",))
    assert "search query is data leaving" in _call(client, "web_search", query="x")
    assert _call(client, "web_fetch", url="https://example.com/") == (
        netmode.FETCH_REFUSAL.format(host="example.com")
    )
    assert _call(client, "web_fetch", url="https://1.1.1.1/") == netmode.BAD_URL_REFUSAL
    # On the owner's default list, and on the session's own: the stub's answer.
    assert _call(client, "web_fetch", url="https://pypi.org/simple/x") == mcp_route.UNAVAILABLE
    assert _call(client, "web_fetch", url="https://docs.example.org/") == mcp_route.UNAVAILABLE


def test_code_uses_the_owner_s_list_from_the_coder_wiring() -> None:
    client, _ = _client(mode="code")

    async def hosts() -> tuple[str, ...]:
        return ("docs.python.org",)

    client.app.state.coder_deps = SimpleNamespace(code_hosts=hosts)  # type: ignore[attr-defined]
    assert _call(client, "web_fetch", url="https://docs.python.org/3/") == mcp_route.UNAVAILABLE
    assert "not on its host list" in _call(client, "web_fetch", url="https://pypi.org/")


def test_a_list_too_long_to_hold_falls_back_to_the_repo_s_host() -> None:
    client, session = _client(mode="code")
    session.repo_host = "gitlab.example.com"

    async def hosts() -> tuple[str, ...]:
        return tuple(f"o{i}.example.com" for i in range(90))

    client.app.state.coder_deps = SimpleNamespace(code_hosts=hosts)  # type: ignore[attr-defined]
    assert "not on its host list" in _call(client, "web_fetch", url="https://o1.example.com/")
    assert _call(client, "web_fetch", url="https://gitlab.example.com/a") == mcp_route.UNAVAILABLE


def test_code_fetches_from_the_repo_s_host() -> None:
    client, session = _client(mode="code")
    assert "not on its host list" in _call(client, "web_fetch", url="https://git.example.net/")
    session.repo_host = "git.example.net"
    assert _call(client, "web_fetch", url="https://git.example.net/x") == mcp_route.UNAVAILABLE


def test_web_and_other_methods_are_untouched_by_the_mode() -> None:
    client, _ = _client(mode="web")
    assert _call(client, "web_search", query="x") == mcp_route.UNAVAILABLE
    client, _ = _client(mode="off")
    unknown = _rpc("tools/call", name="unknown_tool", arguments={})
    assert client.post(URL, json=unknown, headers=AUTH).json()["error"]["code"] == -32602
    note = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "web_fetch"}}
    assert client.post(URL, json=note, headers=AUTH).status_code == 202
    bare = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": "junk"}
    assert client.post(URL, json=bare, headers=AUTH).json()["error"]["code"] == -32602


# --- ask: a question for the owner, in every mode ---------------------------------------


@pytest.mark.parametrize("mode", ["off", "code", "web"])
def test_ask_answers_stop_in_every_mode(mode: str) -> None:
    client, _ = _client(mode=mode)
    body = _rpc(
        "tools/call",
        name="ask",
        arguments={
            "question": "Which?",
            "options": [{"label": "A"}, {"label": "B"}],
            "recommended": 0,
        },
    )
    result = client.post(URL, json=body, headers=AUTH).json()["result"]
    assert result["isError"] is False
    assert "End your turn now" in result["content"][0]["text"]


def test_a_malformed_ask_is_refused_with_why() -> None:
    client, _ = _client()
    assert "Not asked: give 2 to 4 options" in _call(
        client, "ask", question="Which?", options=[{"label": "A"}], recommended=0
    )
