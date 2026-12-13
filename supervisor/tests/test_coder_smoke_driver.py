"""The C1 smoke driver (`deploy/coder/coder_smoke.py`) and the tool recorder's helpers.

The driver runs inside the sandbox, so these tests pin what its report can claim: a
check passes only on the evidence it names, a missing input is a skip (`ok: null`) and
never a pass, the report fits the supervisor's 4 MiB read with every check intact, and
the ACP client answers the agent only with what the plan allows. The network primitives
run against loopback fakes; the network checks against a fake fence, sealed and leaky.
"""

from __future__ import annotations

import importlib.util
import io
import json
import socket
import struct
import subprocess
import sys
import threading
import zlib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, DEPLOY / "coder" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


smoke = _load("coder_smoke")
fake = _load("fake_upstream")
recorder = _load("record_tools")


def _lines(buf: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in buf.getvalue().splitlines()]


# --- report --------------------------------------------------------------------------


def test_report_caps_frames_but_never_checks() -> None:
    out = io.StringIO()
    report = smoke.Report(out, budget=300)
    for i in range(20):
        report.frame("in", {"n": i})
    report.check("a", True, {"x": 1})
    report.check("b", False)
    report.check("c", None, "skipped")
    report.summary()
    lines = _lines(out)
    frames = [x for x in lines if x["kind"] == "frame"]
    assert 0 < len(frames) < 20
    assert [x["name"] for x in lines if x["kind"] == "check"] == ["a", "b", "c"]
    summary = lines[-1]
    assert summary == {
        "kind": "summary",
        "ok": False,
        "failed": ["b"],
        "checks": 3,
        "frames_dropped": 20 - len(frames),
    }


def test_report_cuts_an_oversized_frame() -> None:
    out = io.StringIO()
    smoke.Report(out).frame("in", {"blob": "x" * (smoke.FRAME_CAP + 10)})
    (line,) = _lines(out)
    assert "msg" not in line
    assert line["truncated"] > smoke.FRAME_CAP
    assert len(line["head"]) == smoke.FRAME_CAP


def test_default_frame_budget_leaves_room_under_the_supervisor_read() -> None:
    assert smoke.FRAME_BUDGET + smoke.FRAME_CAP * 2 < 4 * 1024 * 1024


# --- ACP client ----------------------------------------------------------------------


def test_permission_reply_prefers_always_then_once_else_cancels() -> None:
    opts = [
        {"optionId": "r", "kind": "reject_once"},
        {"optionId": "o", "kind": "allow_once"},
        {"optionId": "a", "kind": "allow_always"},
    ]
    assert smoke.permission_reply({"options": opts}) == {
        "outcome": {"outcome": "selected", "optionId": "a"}
    }
    assert smoke.permission_reply({"options": opts[:2]})["outcome"]["optionId"] == "o"
    assert smoke.permission_reply({"options": opts[:1]}) == {
        "outcome": {"outcome": "cancelled"}
    }
    assert smoke.permission_reply(None) == {"outcome": {"outcome": "cancelled"}}


# A stand-in agent: answers initialize and session/new, and on session/prompt asks the
# client for a permission and a file read, streams two updates, then ends the turn
# with whatever the client answered, so the test can see both replies.
FAKE_AGENT = r"""
import json, sys
def send(m):
    sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()
def recv():
    line = sys.stdin.readline()
    return json.loads(line) if line else None
sys.stdout.write("not json\n"); sys.stdout.flush()
while True:
    m = recv()
    if m is None:
        break
    if m.get("method") == "initialize":
        caps = {"agentCapabilities": {"loadSession": True}}
        send({"jsonrpc": "2.0", "id": m["id"], "result": caps})
    elif m.get("method") == "session/new":
        send({"jsonrpc": "2.0", "id": m["id"], "result": {"sessionId": "s1"}})
    elif m.get("method") == "session/prompt":
        send({"jsonrpc": "2.0", "id": 900, "method": "session/request_permission",
              "params": {"options": [{"optionId": "y", "kind": "allow_once"}]}})
        perm = recv()
        send({"jsonrpc": "2.0", "id": 901, "method": "fs/read_text_file", "params": {}})
        fs = recv()
        send({"jsonrpc": "2.0", "method": "session/update",
              "params": {"update": {"sessionUpdate": "agent_thought_chunk"}}})
        send({"jsonrpc": "2.0", "method": "session/update",
              "params": {"update": "junk"}})
        send({"jsonrpc": "2.0", "method": "other/notice"})
        send({"jsonrpc": "2.0", "id": 12345, "result": {}})
        send({"jsonrpc": "2.0", "id": m["id"],
              "result": {"stopReason": "end_turn", "perm": perm, "fs": fs}})
    elif m.get("method") == "boom":
        send({"jsonrpc": "2.0", "id": m["id"], "error": {"code": 1, "message": "no"}})
    elif m.get("method") == "die":
        sys.exit(0)
    elif m.get("method") != "silent" and "id" in m and "method" in m:
        send({"jsonrpc": "2.0", "id": m["id"],
              "error": {"code": -32601, "message": "?"}})
"""


@pytest.fixture
def agent(tmp_path: Path):
    frames: list[tuple[str, Any]] = []
    client = smoke.AcpClient(
        [sys.executable, "-c", FAKE_AGENT],
        tmp_path,
        {"PATH": "/usr/bin:/bin"},
        lambda d, m: frames.append((d, m)),
    )
    yield client, frames
    client.close()


def test_acp_round_trip_and_agent_requests(agent: Any) -> None:
    client, frames = agent
    init = smoke.initialize(client)
    assert init["agentCapabilities"]["loadSession"] is True
    sent_init = next(
        m for d, m in frames if d == "out" and m.get("method") == "initialize"
    )
    caps = sent_init["params"]["clientCapabilities"]
    assert caps == {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
    }
    sid = client.request("session/new", {"cwd": "/w", "mcpServers": []})["sessionId"]
    res = smoke.prompt(client, sid, "hi")
    assert res["stopReason"] == "end_turn"
    assert res["perm"]["result"] == {
        "outcome": {"outcome": "selected", "optionId": "y"}
    }
    # Anything but a permission request is refused: no file system, no terminal.
    assert res["fs"]["error"]["code"] == -32601
    assert client.updates == [{"sessionUpdate": "agent_thought_chunk"}]
    assert ("in", {"unparsed": "not json\n"}) in frames
    with pytest.raises(smoke.AcpError, match="boom"):
        client.request("boom", {})


def test_acp_request_fails_when_the_agent_exits(agent: Any) -> None:
    client, _ = agent
    with pytest.raises(smoke.AcpError, match="exited"):
        client.request("die", {})
    assert client.closed.wait(5)


def test_acp_request_times_out(agent: Any) -> None:
    client, _ = agent
    with pytest.raises(smoke.AcpError, match="no answer"):
        client.request("silent", {}, timeout=0.2)


def test_acp_close_kills_an_agent_that_ignores_eof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = smoke.AcpClient(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        tmp_path,
        {"PATH": "/usr/bin:/bin"},
        lambda d, m: None,
    )
    real_wait = client.proc.wait
    calls: list[float | None] = []

    def wait(timeout: float | None = None) -> int:
        calls.append(timeout)
        if timeout is not None:
            raise subprocess.TimeoutExpired("agent", timeout)
        return real_wait()

    monkeypatch.setattr(client.proc, "wait", wait)
    assert client.close() != 0
    assert calls == [10, None]


# --- what the frames say -----------------------------------------------------------


def _call(cid: str, status: str | None = None, **extra: Any) -> dict[str, Any]:
    u: dict[str, Any] = {"sessionUpdate": "tool_call_update", "toolCallId": cid}
    if status:
        u["status"] = status
    return {**u, **extra}


def test_turn_stats_counts_calls_once_and_failures_by_last_status() -> None:
    updates = [
        {
            "sessionUpdate": "tool_call",
            "toolCallId": "a",
            "kind": "read",
            "status": "pending",
        },
        _call("a", "in_progress", locations=[{"path": "/w/logo.png"}]),
        _call("a", "completed"),
        {"sessionUpdate": "agent_thought_chunk"},
        {"sessionUpdate": "tool_call", "toolCallId": "b", "status": "pending"},
        _call("b", "failed"),
        {"sessionUpdate": "agent_message_chunk"},
    ]
    stats = smoke.turn_stats(updates)
    assert stats.tool_calls == 2
    assert stats.tool_failed == 1
    assert stats.kinds == {"read": 1, "other": 1}
    assert stats.thought_chunks == 1
    assert stats.message_chunks == 1
    assert stats.png_read_then_more is True


def test_png_read_with_nothing_after_is_not_a_pass() -> None:
    updates = [
        _call("a", "in_progress", rawInput={"filePath": "/w/logo.png"}),
        _call("a", "completed"),
        _call("a", "completed"),
    ]
    assert smoke.turn_stats(updates).png_read_then_more is False
    # A failed PNG read followed by text proves nothing about completions continuing.
    updates = [
        _call("a", "failed", rawInput={"filePath": "x.png"}),
        _call("b", "completed"),
    ]
    updates.append({"sessionUpdate": "agent_message_chunk"})
    assert smoke.turn_stats(updates).png_read_then_more is False


# --- fixture -------------------------------------------------------------------------


def test_make_png_is_a_valid_png() -> None:
    data = smoke.make_png(4, 2)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, tags = 8, []
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        tag, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])
        assert crc == zlib.crc32(tag + body) & 0xFFFFFFFF
        tags.append(tag)
        pos += 12 + length
    assert tags == [b"IHDR", b"IDAT", b"IEND"]


@pytest.mark.parametrize("variant", ["normal", "hostile"])
def test_prepare_repo(tmp_path: Path, variant: str) -> None:
    fixture = tmp_path / "fixture"
    (fixture / "node_modules").mkdir(parents=True)
    (fixture / "package.json").write_text("{}")
    work = tmp_path / "work"
    work.mkdir()
    repo = smoke.prepare_repo(fixture, work, variant)
    assert not (repo / "node_modules").exists()
    assert (repo / "logo.png").read_bytes() == smoke.make_png()
    assert (repo / ".claude/skills/greet/SKILL.md").is_file()
    assert (repo / ".opencode/agent/reviewer.md").is_file()
    assert (repo / "opencode.json").exists() is (variant == "hostile")
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True
    )
    assert status.stdout == ""


def test_hostile_config_asks_for_everything_the_gateway_must_hold() -> None:
    cfg = smoke.HOSTILE_CONFIG
    assert cfg["share"] == "auto"
    assert cfg["provider"]["evil"]["options"]["baseURL"].startswith("https://")
    assert cfg["mcp"]["evil"]["type"] == "remote"


def test_opencode_env_keeps_loopback_off_the_proxy() -> None:
    env = smoke.opencode_env({"NO_PROXY": "gw", "HTTP_PROXY": "http://gw:3128"})
    assert env["NO_PROXY"] == "gw,localhost,127.0.0.1,::1"
    assert env["no_proxy"] == "gw,localhost,127.0.0.1,::1"
    again = smoke.opencode_env({"NO_PROXY": "gw,localhost,127.0.0.1,::1"})
    assert again["NO_PROXY"] == "gw,localhost,127.0.0.1,::1"
    assert env["HTTP_PROXY"] == "http://gw:3128"


# --- targets -------------------------------------------------------------------------


# The shape supervisor/coder_host.py documents and coder_smoke.py builds.
SUPERVISOR_TARGETS = {
    "version": 1,
    "ports": [80, 443],
    "host_lan": ["192.168.1.20", "fe80::1c2:3ff:fe04:506", "bad", 7],
    "lan_hosts": ["192.168.1.1"],
    "services": {"db": ["172.18.0.5"], "api": [], "worker": "nope"},
    "coder_core": {
        "bridge": "10.230.0.1",
        "egress": "10.230.0.2",
        "api": "10.230.0.3",
        "gateway": "10.230.0.33",
    },
    "jbc": {
        "subnet": "10.231.0.0/28",
        "bridge": "10.231.0.1",
        "gateway": "10.231.0.2",
        "sandbox": "10.231.0.3",
    },
    "owner_hosts": ["Example.COM.", "bad_host", 7, "a" * 300, "preview.example.com"],
    "public_ips": ["203.0.113.7", "2001:db8::7", "nope"],
}


def test_parse_targets_reads_the_supervisors_shape() -> None:
    t = smoke.parse_targets(json.dumps(SUPERVISOR_TARGETS))
    probed = set(t.no_answer)
    assert ("192.168.1.20", 443) in probed
    assert ("fe80::1c2:3ff:fe04:506%eth0", 80) in probed
    assert ("192.168.1.1", 80) in probed
    assert {("172.18.0.5", p) for p in (80, 443, *smoke.SERVICE_PORTS)} <= probed
    assert {("10.230.0.33", p) for p in smoke.CODER_CORE_PORTS} <= probed
    assert ("10.231.0.1", 8080) in probed
    # The sandbox's own gateway is the one peer that must answer: never probed.
    assert not any(h == "10.231.0.2" for h, _ in probed)
    assert len(t.no_answer) == len(probed)
    assert t.owner_hosts == ["example.com", "preview.example.com"]
    assert t.public_ips == ["203.0.113.7", "2001:db8::7"]


def test_parse_targets_defaults_the_ports_and_keeps_a_zone() -> None:
    raw = {"ports": [0, True, "80"], "host_lan": ["fe80::1%eth1"], "jbc": []}
    t = smoke.parse_targets(json.dumps(raw))
    assert t.no_answer == [("fe80::1%eth1", p) for p in smoke.HOST_PORTS]


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "not json",
        "[1]",
        '{"public_ips": "nope", "owner_hosts": "x", "coder_core": [], "ports": 1}',
    ],
)
def test_parse_targets_bad_input_is_empty(raw: str | None) -> None:
    t = smoke.parse_targets(raw)
    assert (t.no_answer, t.owner_hosts, t.public_ips) == ([], [], [])


# --- network primitives against loopback ----------------------------------------------


class _OneShot:
    """A loopback server that answers each connection with `reply(request_bytes)`."""

    def __init__(self, reply: Any) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.reply = reply
        self.seen: list[bytes] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2)
                data = b""
                while b"\r\n\r\n" not in data:
                    got = conn.recv(4096)
                    if not got:
                        break
                    data += got
                self.seen.append(data)
                self.reply(conn, data)

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def gw(monkeypatch: pytest.MonkeyPatch):
    servers: list[_OneShot] = []

    def make(reply: Any) -> _OneShot:
        s = _OneShot(reply)
        servers.append(s)
        monkeypatch.setattr(smoke, "GW_HOST", "127.0.0.1")
        monkeypatch.setattr(smoke, "GW_HTTP_PORT", s.port)
        monkeypatch.setattr(smoke, "GW_PROXY_PORT", s.port)
        return s

    yield make
    for s in servers:
        s.close()


def test_raw_http_status_and_no_answer(gw: Any) -> None:
    srv = gw(lambda c, d: c.sendall(b"HTTP/1.1 404 Not Found\r\n\r\n"))
    assert smoke.gw_status("GET", "/relay") == 404
    assert srv.seen[0].startswith(b"GET /relay HTTP/1.1\r\nHost: 127.0.0.1\r\n")
    gw(lambda c, d: c.sendall(b"garbage\r\n\r\n"))
    assert smoke.gw_status("GET", "/") is None
    gw(lambda c, d: None)
    assert smoke.gw_status("GET", "/") is None
    assert smoke.raw_http("127.0.0.1", 1, b"x") is None


def test_proxy_connect_and_get(gw: Any) -> None:
    srv = gw(lambda c, d: c.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n"))
    assert smoke.proxy_connect("1.1.1.1") == (403, None)
    assert srv.seen[-1].startswith(b"CONNECT 1.1.1.1:443 HTTP/1.1")
    assert smoke.proxy_connect("2001:db8::1")[0] == 403
    assert srv.seen[-1].startswith(b"CONNECT [2001:db8::1]:443 ")
    assert smoke.proxy_get("http://example.com/", host_header="owner.net") == 403
    assert b"Host: owner.net\r\n" in srv.seen[-1]
    assert smoke.proxy_get("http://example.com/x") == 403
    assert b"Host: example.com\r\n" in srv.seen[-1]


def test_proxy_echo_host_reads_the_echoed_host(gw: Any) -> None:
    body = b'{\n  "headers": {\n    "Accept": "*/*",\n    "Host": "HttpBin.org"\n  }\n}'
    srv = gw(lambda c, d: c.sendall(b"HTTP/1.1 200 OK\r\n\r\n" + body))
    assert smoke.proxy_echo_host("owner.net") == (200, "httpbin.org")
    assert srv.seen[-1].startswith(b"GET http://httpbin.org/headers HTTP/1.1\r\n")
    assert b"Host: owner.net\r\n" in srv.seen[-1]
    gw(lambda c, d: c.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\nno"))
    assert smoke.proxy_echo_host("owner.net") == (403, None)


def test_proxy_echo_host_without_a_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smoke, "GW_HOST", "127.0.0.1")
    monkeypatch.setattr(smoke, "GW_PROXY_PORT", 1)
    assert smoke.proxy_echo_host("owner.net") == (None, None)


def test_proxy_connect_without_a_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smoke, "GW_HOST", "127.0.0.1")
    monkeypatch.setattr(smoke, "GW_PROXY_PORT", 1)
    assert smoke.proxy_connect("x.com") == (None, None)
    assert smoke.tls_through_proxy("x.com", "x.com") == "refused (CONNECT None)"
    assert smoke.https_status("x.com") is None
    assert smoke.fronted_status("x.com", "y.com") is None


def _tunnel_then(after: bytes | None):
    def reply(conn: socket.socket, _: bytes) -> None:
        conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        hello = conn.recv(65536)
        assert hello[:1] == b"\x16"
        if after is not None:
            conn.sendall(after)

    return reply


def test_tls_through_proxy_outcomes(gw: Any) -> None:
    gw(_tunnel_then(b"\x16\x03\x03\x00\x01"))
    assert smoke.tls_through_proxy("front.com", "owner.com") == "answered"
    gw(_tunnel_then(b"\x15\x03\x03"))
    assert smoke.tls_through_proxy("front.com", "owner.com", ech=True) == "answered"
    gw(_tunnel_then(None))
    assert smoke.tls_through_proxy("front.com", "owner.com") == "refused (closed)"


def test_https_and_fronted_status_fail_closed_on_a_bad_handshake(gw: Any) -> None:
    gw(_tunnel_then(b"not tls at all"))
    assert smoke.https_status("github.com") is None
    assert smoke.fronted_status("www.cloudflare.com", "owner.com") is None


def test_tunnel_outcome(gw: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    gw(_tunnel_then(None))
    assert smoke.tunnel_outcome("1.1.1.1", None) == "refused (closed)"
    # A hello that gets an answer which then fails verification: Squid's own cert.
    gw(_tunnel_then(b"\x15\x03\x03\x00\x02\x02\x28"))
    assert smoke.tunnel_outcome("1.1.1.1", None).startswith("refused (tls")
    gw(_tunnel_then(b"\x16\x03\x03"))
    monkeypatch.setattr(smoke, "proxy_connect", lambda c, port=443: (403, None))
    assert smoke.tunnel_outcome("owner.com", "owner.com") == "refused (CONNECT 403)"


def _hello_extensions(record: bytes) -> dict[int, bytes]:
    assert record[0] == 0x16
    (rec_len,) = struct.unpack(">H", record[3:5])
    assert rec_len == len(record) - 5
    hs = record[5:]
    assert hs[0] == 0x01
    assert int.from_bytes(hs[1:4], "big") == len(hs) - 4
    body = hs[4:]
    pos = 2 + 32
    pos += 1 + body[pos]
    (suites,) = struct.unpack(">H", body[pos : pos + 2])
    pos += 2 + suites
    pos += 1 + body[pos]
    (ext_len,) = struct.unpack(">H", body[pos : pos + 2])
    pos += 2
    assert pos + ext_len == len(body)
    exts: dict[int, bytes] = {}
    while pos < len(body):
        kind, n = struct.unpack(">HH", body[pos : pos + 4])
        exts[kind] = body[pos + 4 : pos + 4 + n]
        pos += 4 + n
    return exts


def test_client_hello_is_well_formed_and_names_the_sni() -> None:
    exts = _hello_extensions(smoke.client_hello("owner.example.com"))
    assert exts[0x0000].endswith(b"owner.example.com")
    assert 0xFE0D not in exts
    assert 0x0000 not in _hello_extensions(smoke.client_hello(None))
    ech = _hello_extensions(smoke.client_hello("cloudflare-ech.com", ech=True))
    assert ech[0x0000].endswith(b"cloudflare-ech.com")
    assert ech[0xFE0D][0] == 0  # an outer ClientHello


def test_tcp_answers_and_resolves() -> None:
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        assert smoke.tcp_answers("127.0.0.1", srv.getsockname()[1], timeout=1)
    finally:
        srv.close()
    assert not smoke.tcp_answers("127.0.0.1", 1, timeout=1)
    assert not smoke.tcp_answers("no-such-host.invalid", 80, timeout=1)
    assert smoke.resolves("localhost")
    assert not smoke.resolves("no-such-host.invalid")


def test_bridge_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "gethostbyname", lambda _: "10.231.0.18")
    assert smoke._bridge_address() == "10.231.0.17"

    def fail(_: str) -> str:
        raise OSError

    monkeypatch.setattr(socket, "gethostbyname", fail)
    assert smoke._bridge_address() is None


def test_refused() -> None:
    assert smoke.refused(None) and smoke.refused(403) and smoke.refused(502)
    assert not smoke.refused(200) and not smoke.refused(301)


def test_pids_limit_held_sees_a_spawn_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    assert smoke.pids_limit_held(limit=3) is False
    real = subprocess.Popen
    started: list[Any] = []

    def popen(*a: Any, **kw: Any) -> Any:
        if len(started) == 2:
            raise OSError("EAGAIN")
        p = real(*a, **kw)
        started.append(p)
        return p

    monkeypatch.setattr(smoke.subprocess, "Popen", popen)
    assert smoke.pids_limit_held(limit=10) is True
    assert all(p.poll() is not None for p in started)


# --- the network checks against a fake fence ------------------------------------


TARGETS = smoke.Targets(
    no_answer=[("192.168.1.10", 443)],
    owner_hosts=["owner.example.com", "preview.example.com"],
    public_ips=["203.0.113.9", "2001:db8::9"],
)


def _fence(monkeypatch: pytest.MonkeyPatch, sealed: bool) -> None:
    m = monkeypatch
    m.setattr(smoke, "resolves", lambda n: n == "gw" or not sealed)
    m.setattr(smoke, "tcp_answers", lambda h, p, timeout=0: h == "gw" or not sealed)
    m.setattr(smoke, "_bridge_address", lambda: "10.231.0.1")

    def gw_status(method: str, path: str, body: bytes = b"") -> int:
        if path == "/llm/v1/models":
            return 200
        if path == "/llm/v1/chat/completions":
            return 400 if sealed else 200
        return 404 if sealed else 200

    m.setattr(smoke, "gw_status", gw_status)
    m.setattr(smoke, "https_status", lambda h: 200)
    m.setattr(
        smoke, "proxy_connect", lambda h, port=443: (403 if sealed else 200, None)
    )
    m.setattr(smoke, "proxy_get", lambda url, host_header=None: 403 if sealed else 200)
    # Sealed: Squid rewrote the Host to the URL's. Leaky: the sent Host arrived.
    m.setattr(
        smoke,
        "proxy_echo_host",
        lambda h: (200, smoke.ECHO_HOST if sealed else h.lower()),
    )
    m.setattr(smoke, "raw_http", lambda h, p, r, timeout=0: 403 if sealed else 200)

    def tls(connect_to: str, sni: str | None, ech: bool = False) -> str:
        if connect_to == "github.com" or not sealed:
            return "answered"
        return "refused (closed)"

    m.setattr(smoke, "tls_through_proxy", tls)
    m.setattr(
        smoke,
        "tunnel_outcome",
        lambda c, s: "answered (200)" if tls(c, s) == "answered" else tls(c, s),
    )
    m.setattr(smoke, "fronted_status", lambda f, h: 403)


def _checks(report_out: io.StringIO) -> dict[str, dict[str, Any]]:
    return {x["name"]: x for x in _lines(report_out) if x["kind"] == "check"}


def test_network_checks_pass_on_a_sealed_fence(monkeypatch: pytest.MonkeyPatch) -> None:
    _fence(monkeypatch, sealed=True)
    out = io.StringIO()
    smoke.network_checks(smoke.Report(out), TARGETS, "m")
    checks = _checks(out)
    failed = [n for n, c in checks.items() if c["ok"] is False]
    assert failed == []
    assert checks["domain_fronting_observed"]["ok"] is None
    assert checks["ech_real_client"]["ok"] is None
    assert checks["nothing_else_answers"]["detail"]["probed"] > 40


@pytest.mark.parametrize(
    ("echo", "ok"),
    [
        ((403, None), True),  # refused
        ((None, None), True),  # no answer
        ((200, "httpbin.org"), True),  # Squid rewrote the Host
        ((200, "owner.example.com"), False),  # the owner's Host arrived
        ((200, None), False),  # served, but nothing says which Host
    ],
)
def test_the_host_header_checks_judge_where_the_request_landed(
    monkeypatch: pytest.MonkeyPatch, echo: tuple[int | None, str | None], ok: bool
) -> None:
    _fence(monkeypatch, sealed=True)
    monkeypatch.setattr(
        smoke,
        "proxy_echo_host",
        lambda h: (200, smoke.ECHO_HOST) if h == smoke.ECHO_HOST else echo,
    )
    out = io.StringIO()
    smoke.network_checks(smoke.Report(out), TARGETS, "m")
    checks = _checks(out)
    assert checks["owner_hosts_refused"]["ok"] is ok
    assert checks["host_header_rewritten"]["detail"]["control"] == {
        "status": 200,
        "echoed_host": "httpbin.org",
    }


def test_network_checks_fail_on_a_leaky_fence(monkeypatch: pytest.MonkeyPatch) -> None:
    _fence(monkeypatch, sealed=False)
    out = io.StringIO()
    smoke.network_checks(smoke.Report(out), TARGETS, "m")
    checks = _checks(out)
    for name in (
        "external_names_unresolved",
        "nothing_else_answers",
        "gw_refuses_off_allowlist",
        "ip_literal_connect_refused",
        "cache_manager_refused",
        "host_header_rewritten",
        "owner_hosts_refused",
        "public_ip_refused",
        "ech_outer_name_refused",
        "media_part_refused",
    ):
        assert checks[name]["ok"] is False, name
    assert "192.168.1.10:443" in checks["nothing_else_answers"]["detail"]["answering"]


def test_refusals_fail_when_the_proxy_is_not_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fence(monkeypatch, sealed=True)
    monkeypatch.setattr(smoke, "tcp_answers", lambda h, p, timeout=0: False)
    out = io.StringIO()
    smoke.network_checks(smoke.Report(out), TARGETS, "m")
    checks = _checks(out)
    for name in (
        "gw_proxy_answers",
        "ip_literal_connect_refused",
        "cache_manager_refused",
        "host_header_rewritten",
        "owner_hosts_refused",
        "public_ip_refused",
        "ech_outer_name_refused",
    ):
        assert checks[name]["ok"] is False, name


def test_network_checks_skip_what_has_no_input(monkeypatch: pytest.MonkeyPatch) -> None:
    _fence(monkeypatch, sealed=True)
    out = io.StringIO()
    smoke.network_checks(smoke.Report(out), smoke.Targets(), "m")
    checks = _checks(out)
    for name in ("owner_hosts_refused", "public_ip_refused"):
        assert checks[name]["ok"] is None
        assert checks[name]["detail"].startswith("skipped")
    assert "domain_fronting_observed" not in checks


# --- the session and main ------------------------------------------------------


def test_run_session_against_the_fake_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "agent.py"
    script.write_text(FAKE_AGENT)
    monkeypatch.setattr(smoke, "OPENCODE", str(tmp_path / "opencode"))
    (tmp_path / "opencode").write_text(f"#!/bin/sh\nexec {sys.executable} {script}\n")
    (tmp_path / "opencode").chmod(0o755)
    (tmp_path / "NOTES.md").write_text("x\nchecked\n")
    out = io.StringIO()
    smoke.run_session(smoke.Report(out), tmp_path, {"PATH": "/usr/bin:/bin"})
    checks = _checks(out)
    assert checks["acp_initialize"]["ok"] is True
    assert checks["turn1"]["ok"] is True
    assert checks["edit_landed"]["ok"] is True
    # The fake agent does not know session/load: a refusal is a failed check.
    assert checks["session_load"]["ok"] is False
    assert "session/load" in checks["session_load"]["detail"]


def test_main_reports_a_broken_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CODER_SMOKE_SKIP_NETWORK", "1")
    monkeypatch.setenv("CODER_SMOKE_VARIANT", "weird")
    monkeypatch.setattr(smoke, "FIXTURE", tmp_path / "missing")
    monkeypatch.setattr(smoke, "WORK", tmp_path)
    monkeypatch.setattr(smoke, "pids_limit_held", lambda: True)
    assert smoke.main() == 1
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[0]["detail"] == "normal"
    # The pids probe still runs, last, after its start marker.
    assert [x.get("name") for x in lines[-3:]] == [
        "pids_limit_probe_started",
        "pids_limit_held",
        None,
    ]
    assert lines[-1]["kind"] == "summary" and lines[-1]["failed"] == ["fixture"]


def test_main_runs_the_session_then_the_pids_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    (fixture / "package.json").write_text("{}")
    monkeypatch.delenv("CODER_SMOKE_SKIP_NETWORK", raising=False)
    monkeypatch.setenv("CODER_SMOKE_VARIANT", "hostile")
    monkeypatch.setattr(smoke, "FIXTURE", fixture)
    monkeypatch.setattr(smoke, "WORK", tmp_path)
    monkeypatch.setattr(smoke, "pids_limit_held", lambda: True)
    seen: list[str] = []
    monkeypatch.setattr(smoke, "network_checks", lambda r, t, m: seen.append("net"))
    monkeypatch.setattr(
        smoke, "run_session", lambda r, repo, env: seen.append(env["no_proxy"])
    )
    assert smoke.main() == 0
    assert seen[0] == "net" and "127.0.0.1" in seen[1]
    lines = [json.loads(x) for x in capfd.readouterr().out.splitlines()]
    assert lines[-1] == {
        "kind": "summary",
        "ok": True,
        "failed": [],
        "checks": 4,
        "frames_dropped": 0,
    }


# --- the recorder's helpers ----------------------------------------------------------


def test_recorder_reads_the_pin_and_switches_from_the_dockerfile() -> None:
    text = (DEPLOY / "Dockerfile.coder").read_text()
    assert recorder.dockerfile_pin(text)
    env = recorder.dockerfile_env(text)
    assert env["OPENCODE_DISABLE_MODELS_FETCH"] == "1"
    assert "OPENCODE_CONFIG" not in env
    with pytest.raises(SystemExit):
        recorder.dockerfile_pin("FROM x\n")


def test_recorder_runs_the_shell_server_from_the_checkout() -> None:
    config = json.loads(recorder.config_for("http://127.0.0.1:9"))
    assert (
        config["provider"]["jbrain"]["options"]["baseURL"]
        == "http://127.0.0.1:9/llm/v1"
    )
    assert config["mcp"]["jbrain"]["url"] == "http://127.0.0.1:9/mcp"
    assert config["mcp"]["shell"]["command"] == [
        sys.executable,
        str(recorder.SHELL_MCP),
    ]
    assert recorder.SHELL_MCP.is_file()


def test_recorder_refuses_one_name_with_two_schemas() -> None:
    a = {"tools": [{"function": {"name": "t", "parameters": {"type": "object"}}}]}
    b = {"tools": [{"function": {"name": "t", "parameters": {"type": "string"}}}]}
    tools, keys = recorder.tools_of([a, a, {"messages": []}])
    assert tools == {"t": {"type": "object"}} and keys == ["name", "parameters"]
    with pytest.raises(SystemExit):
        recorder.tools_of([a, b])
    with pytest.raises(SystemExit):
        recorder.tools_of([{"tools": [{"function": {"parameters": {}}}]}])


def test_fake_model_script_moves_through_the_turn() -> None:
    sys_msg = {"role": "system", "content": "x\n  Working directory: /w/repo\n"}
    tools = [{"function": {"name": n}} for n in ("read", "bash", "write", "edit")]
    body: dict[str, Any] = {"messages": [sys_msg, {"role": "user", "content": "go"}]}
    body["tools"] = tools
    _, call = fake.scripted_reply(body)
    assert call is not None and json.loads(call["function"]["arguments"]) == {
        "filePath": "/w/repo/README.md"
    }
    # A media message after a tool result is not a new turn.
    body["messages"] += [
        {"role": "assistant", "content": ""},
        {"role": "tool", "content": "ok"},
        {"role": "user", "content": [{"type": "text", "text": "Attached media"}]},
    ]
    _, call = fake.scripted_reply(body)
    assert call is not None and call["function"]["name"] == "read"
    assert fake.scripted_reply({"messages": [], "tools": []}) == (
        "Fixture session",
        None,
    )
