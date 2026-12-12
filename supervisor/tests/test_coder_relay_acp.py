"""coder-relay's ACP bridge and preview proxy (deploy/coder/relay/coder_relay.py;
CODER_SESSIONS_PLAN §3 step 6, §5 C3).

Driven over real loopback sockets against a fake agent (a small Python child that
speaks lines on stdio as `opencode acp` does), so what is pinned is the transport: every
agent line numbered and kept in a bounded replay buffer, a reconnect replaying from any
sequence (with a gap marker once lines were evicted), one client at a time with the
newest winning, oversize lines dropped and marked, and the agent outliving its clients.
The preview proxy dials the sandbox's own loopback on the dev-server port pool only.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import struct
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

RELAY_PY = (
    Path(__file__).resolve().parents[2]
    / "deploy"
    / "coder"
    / "relay"
    / "coder_relay.py"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("coder_relay_acp", RELAY_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["coder_relay_acp"] = module
    spec.loader.exec_module(module)
    return module


relay = _load()

KEY = "a2tra2tra2tra2tra2traw=="

# The fake agent: echoes each line back as `{"echo": ...}`; `big` writes a line over the
# limit then a normal one; `quit` writes a long stderr and exits 7; `noisy` floods
# stderr; `orphan` exits leaving a child on its stderr; `spam` writes 50 lines.
AGENT = r"""
import json, subprocess, sys, time
for line in sys.stdin:
    line = line.strip()
    if line == '"big"':
        sys.stdout.write("x" * 5000 + "\n" + json.dumps({"after": "big"}) + "\n")
    elif line == '"partial"':
        sys.stdout.write("y" * 5000)
        sys.stdout.flush()
        time.sleep(0.2)
        sys.stdout.write("y" * 10 + "\n" + json.dumps({"after": "partial"}) + "\n")
    elif line == '"quit"':
        sys.stdout.flush()
        sys.stderr.write("e" * 5000 + "no provider configured\n")
        sys.exit(7)
    elif line == '"noisy"':
        sys.stderr.write("n" * 300_000)
        sys.stderr.flush()
        sys.stdout.write(json.dumps({"after": "noisy"}) + "\n")
    elif line == '"orphan"':
        subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        )
        sys.stdout.flush()
        sys.exit(3)
    elif line == '"spam"':
        for i in range(50):
            sys.stdout.write(json.dumps({"n": i, "pad": "p" * 100}) + "\n")
    elif line == '"blank"':
        sys.stdout.write("   \n" + json.dumps({"after": "blank"}) + "\n")
    else:
        sys.stdout.write(json.dumps({"echo": line}) + "\n")
    sys.stdout.flush()
"""


def make_config(tmp_path: Path, **overrides: Any) -> Any:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    agent = tmp_path / "agent.py"
    agent.write_text(AGENT)
    base: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": 0,
        "home": str(home),
        "work_dir": str(home / "work"),
        "acp": (sys.executable, str(agent)),
        "line_limit": 4096,
    }
    base.update(overrides)
    return relay.Config(**base)


@pytest.fixture
async def server(tmp_path: Path) -> AsyncIterator[Any]:
    r = relay.Relay(make_config(tmp_path))
    await r.start()
    yield r
    await r.close()


def masked(opcode: int, payload: bytes, *, fin: bool = True) -> bytes:
    mask = b"\x01\x02\x03\x04"
    n = len(payload)
    b0 = (0x80 if fin else 0) | opcode
    if n < 126:
        head = struct.pack("!BB", b0, 0x80 | n)
    elif n < 1 << 16:
        head = struct.pack("!BBH", b0, 0x80 | 126, n)
    else:
        head = struct.pack("!BBQ", b0, 0x80 | 127, n)
    return head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload))


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    b0, b1 = await asyncio.wait_for(reader.readexactly(2), 5)
    n = b1 & 0x7F
    if n == 126:
        (n,) = struct.unpack("!H", await reader.readexactly(2))
    elif n == 127:
        (n,) = struct.unpack("!Q", await reader.readexactly(8))
    return b0 & 0x0F, await reader.readexactly(n)


class Client:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer

    async def frame(self) -> tuple[str, Any]:
        """('line', (seq, kind, obj)), ('text', obj) or ('close', code)."""
        opcode, data = await read_frame(self.reader)
        if opcode == 2:
            seq, kind = struct.unpack("!QB", data[:9])
            return "line", (seq, kind, json.loads(data[9:]))
        if opcode == 1:
            return "text", json.loads(data)
        assert opcode == 8
        return "close", struct.unpack("!H", data)[0]

    async def lines(self, count: int) -> list[tuple[int, int, Any]]:
        out = []
        while len(out) < count:
            what, value = await self.frame()
            if what == "line":
                out.append(value)
        return out

    async def until(self, predicate: Any) -> tuple[int, int, Any]:
        while True:
            what, value = await self.frame()
            if what == "line" and predicate(value[2]):
                return value

    def send(self, payload: bytes, opcode: int = 1) -> None:
        self.writer.write(masked(opcode, payload))


async def connect(port: int, after: int | None = 0) -> tuple[Client, dict[str, Any]]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        b"GET /relay HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + KEY.encode() + b"\r\n\r\n"
    )
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    assert head.startswith(b"HTTP/1.1 101 ")
    client = Client(reader, writer)
    hello: dict[str, Any] = {}
    if after is not None:
        client.send(json.dumps({"after": after}).encode())
        what, hello = await client.frame()
        assert what == "text" and hello["relay"] == "hello"
    return client, hello


# --- the replay buffer ----------------------------------------------------------------


async def test_replay_buffer_numbers_evicts_and_slices() -> None:
    buf = relay.ReplayBuffer(10)
    assert buf.first_seq == 1 and buf.since(0) == []
    changed = buf.changed
    assert buf.append(0, b"aaaa") == 1
    assert changed.is_set() and buf.changed is not changed
    buf.append(0, b"bbbb")
    buf.append(0, b"cccc")
    # 12 bytes over a 10-byte cap: the oldest went.
    assert buf.first_seq == 2 and [e[0] for e in buf.since(0)] == [2, 3]
    assert [e[0] for e in buf.since(2)] == [3]
    assert buf.since(3) == [] and buf.since(99) == []
    # The newest line stays even alone over the cap.
    buf.append(1, b"z" * 50)
    assert [e[0] for e in buf.since(0)] == [4] and buf.size == 50


async def test_replay_buffer_compacts_its_head() -> None:
    buf = relay.ReplayBuffer(1)
    for _ in range(3000):
        buf.append(0, b"ab")
    assert buf.first_seq == 3000 and [e[0] for e in buf.since(0)] == [3000]
    assert len(buf._entries) < 3000


@pytest.mark.parametrize(
    ("opcode", "data", "ok"),
    [
        (1, b'{"after": 5}', 5),
        (1, b'{"after": 0}', 0),
        (2, b'{"after": 5}', None),
        (1, b"not json", None),
        (1, b"[1]", None),
        (1, b'{"after": -1}', -1),
        (1, b'{"after": -2}', None),
        (1, b'{"after": true}', None),
        (1, b'{"after": 1, "x": 2}', None),
    ],
)
def test_parse_after(opcode: int, data: bytes, ok: int | None) -> None:
    if ok is None:
        with pytest.raises(relay.WsClose) as exc:
            relay.parse_after(opcode, data)
        assert exc.value.code == 1008
    else:
        assert relay.parse_after(opcode, data) == ok


# --- the bridge -----------------------------------------------------------------------


async def test_lines_are_numbered_echoed_and_replayed(server: Any) -> None:
    client, hello = await connect(server.port)
    boot = hello.pop("boot")
    assert hello == {"relay": "hello", "first": 1, "next": 2, "agent": 1}
    # A nonce per relay process: the agent generation restarts at 1 with the relay.
    assert boot == server.agent.boot and len(boot) == 16
    started = await client.lines(1)
    assert started[0][:2] == (1, relay.KIND_RELAY)
    assert started[0][2]["relay"] == "started"
    client.send(b'{"jsonrpc":"2.0","id":1}')
    seq, kind, obj = (await client.lines(1))[0]
    assert (seq, kind) == (2, relay.KIND_AGENT)
    assert json.loads(obj["echo"]) == {"jsonrpc": "2.0", "id": 1}
    client.send(b'"blank"')
    blank = await client.until(lambda o: o.get("after") == "blank")
    # The whitespace-only line was not kept.
    assert blank[0] == 3
    client.send(b"", opcode=8)
    assert await client.frame() == ("close", 1000)
    # A reconnect from 1 replays everything after it, in order, then follows.
    again, hello = await connect(server.port, after=1)
    assert hello["next"] == 4
    assert [s for s, _, _ in await again.lines(2)] == [2, 3]
    again.send(b'"x"')
    assert (await again.lines(1))[0][0] == 4
    again.writer.close()


async def test_from_now_skips_everything_before(server: Any) -> None:
    client, _ = await connect(server.port)
    client.send(b'"one"')
    await client.until(lambda o: "echo" in o)
    client.writer.close()
    late, hello = await connect(server.port, after=-1)
    assert hello["next"] == 3
    late.send(b'"two"')
    seq, _, obj = (await late.lines(1))[0]
    assert seq == 3 and obj == {"echo": '"two"'}
    late.writer.close()


async def test_a_gap_is_said_when_lines_were_evicted(tmp_path: Path) -> None:
    r = relay.Relay(make_config(tmp_path, replay_bytes=1000))
    await r.start()
    try:
        client, _ = await connect(r.port)
        client.send(b'"spam"')
        await client.until(lambda o: o.get("n") == 49)
        client.writer.close()
        late, _ = await connect(r.port, after=1)
        what, gap = await late.frame()
        assert what == "text" and gap["relay"] == "gap"
        assert gap["first"] > 2
        first = (await late.lines(1))[0][0]
        assert first == gap["first"]
        late.writer.close()
    finally:
        await r.close()


async def test_oversize_lines_are_dropped_and_marked(server: Any) -> None:
    client, _ = await connect(server.port)
    client.send(b'"big"')
    marker = await client.until(
        lambda o: o.get("relay") == "oversize" or o.get("after") == "big"
    )
    assert marker[1] == relay.KIND_RELAY and marker[2] == {"relay": "oversize"}
    after = await client.until(lambda o: o.get("after") == "big")
    assert after[1] == relay.KIND_AGENT
    # A long line split over two reads is marked once, and the next line survives.
    client.send(b'"partial"')
    nxt = await client.until(
        lambda o: o.get("after") == "partial" or o.get("relay") == "oversize"
    )
    assert nxt[2] == {"relay": "oversize"}
    await client.until(lambda o: o.get("after") == "partial")
    client.writer.close()


async def test_the_agent_exit_is_marked_and_the_next_client_restarts_it(
    server: Any,
) -> None:
    client, _ = await connect(server.port)
    client.send(b'"quit"')
    exited = await client.until(lambda o: o.get("relay") == "exit")
    assert exited[2]["code"] == 7
    # Only the tail of what it said on the way out, ending where it ended.
    tail = exited[2]["stderr"]
    assert tail.endswith("no provider configured\n")
    assert len(tail) == relay.ERR_TAIL_BYTES
    assert not server.agent.running
    client.writer.close()
    again, _ = await connect(server.port, after=exited[0])
    restarted = (await again.lines(1))[0]
    assert restarted[2]["relay"] == "started"
    again.send(b'"ok"')
    assert "echo" in (await again.lines(1))[0][2]
    again.writer.close()


async def read_close(client: Client) -> int:
    while True:
        what, value = await client.frame()
        if what == "close":
            return value


async def test_writes_to_a_dead_agent_close_1011(server: Any) -> None:
    client, _ = await connect(server.port)
    client.send(b'"quit"')
    await client.until(lambda o: o.get("relay") == "exit")
    client.send(b'"hello"')
    assert await read_close(client) == 1011
    client.writer.close()


async def test_a_new_client_replaces_the_old(server: Any) -> None:
    first, _ = await connect(server.port)
    await first.lines(1)
    second, _ = await connect(server.port, after=1)
    # The first socket is dropped.
    assert await asyncio.wait_for(first.reader.read(), 5) == b""
    second.send(b'"hi"')
    assert "echo" in (await second.lines(1))[0][2]
    second.writer.close()


@pytest.mark.parametrize(
    ("first", "code"),
    [
        (masked(1, b'{"after": "x"}'), 1008),
        (masked(1, b"x", fin=True)[:2] + b"\x00" * 4 + b"x", 1008),
        (b"\x81\x01x", 1002),
    ],
    ids=["bad-after", "garbage", "unmasked"],
)
async def test_a_bad_first_message_closes(server: Any, first: bytes, code: int) -> None:
    client, _ = await connect(server.port, after=None)
    client.writer.write(first)
    assert await read_close(client) == code
    client.writer.close()


async def test_a_silent_client_is_closed(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "FIRST_MESSAGE_TIMEOUT_S", 0.05)
    client, _ = await connect(server.port, after=None)
    assert await read_close(client) == 1008
    client.writer.close()


async def test_a_newline_in_a_message_closes_1007(server: Any) -> None:
    client, _ = await connect(server.port)
    client.send(b'{"a":1}\n{"b":2}')
    assert await read_close(client) == 1007
    client.writer.close()


async def test_an_agent_that_cannot_start_closes_1011(tmp_path: Path) -> None:
    r = relay.Relay(make_config(tmp_path, acp=(str(tmp_path / "missing"),)))
    await r.start()
    try:
        client, _ = await connect(r.port, after=None)
        client.send(b'{"after": 0}')
        assert await read_close(client) == 1011
        client.writer.close()
    finally:
        await r.close()


async def test_relay_refuses_a_non_upgrade(server: Any) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    writer.write(b"GET /relay HTTP/1.1\r\n\r\n")
    assert (await reader.read()).startswith(b"HTTP/1.1 400 ")
    writer.close()


async def test_agent_runs_in_the_work_dir_when_it_exists(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    Path(config.work_dir).mkdir()
    agent = relay.Agent(config)
    await agent.ensure()
    await agent.ensure()  # already running: a no-op
    assert agent.running
    await agent.stop()
    assert not agent.running
    with pytest.raises(ConnectionError):
        await agent.write(b"x")
    await relay.Agent(config).stop()


# --- the preview proxy ----------------------------------------------------------------


def preview_port(*, listening: bool) -> tuple[int, socket.socket | None]:
    """A port in the preview range, bound (and listening) or known free."""
    for port in relay.PREVIEW_PORTS:
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            sock.close()
            continue
        if not listening:
            sock.close()
            return port, None
        return port, sock
    pytest.skip("no free port in the preview range")


@pytest.fixture
async def dev_server() -> AsyncIterator[tuple[int, list[bytes]]]:
    seen: list[bytes] = []
    port, sock = preview_port(listening=True)
    assert sock is not None

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        head = await reader.readuntil(b"\r\n\r\n")
        length = 0
        for line in head.split(b"\r\n"):
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":")[1])
        body = await reader.readexactly(length)
        seen.append(head + body)
        payload = b"x" * 3000 if b"/big" in head else b"hello " + body
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(payload) + payload
        )
        await writer.drain()
        writer.close()

    srv = await asyncio.start_server(handle, sock=sock)
    yield port, seen
    srv.close()
    await srv.wait_closed()


async def raw(port: int, data: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    await writer.drain()
    out = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return out


async def test_preview_proxies_to_loopback_with_a_fixed_host(
    server: Any, dev_server: tuple[int, list[bytes]]
) -> None:
    port, seen = dev_server
    out = await raw(
        server.port,
        f"GET /preview/{port}/src/main.js?import HTTP/1.1\r\nHost: gw\r\n"
        "Accept: */*\r\nConnection: keep-alive\r\nUpgrade: h2c\r\n\r\n".encode(),
    )
    assert out.startswith(b"HTTP/1.1 200 OK") and out.endswith(b"hello ")
    assert seen[0].startswith(b"GET /src/main.js?import HTTP/1.1\r\n")
    assert f"Host: localhost:{port}".encode() in seen[0]
    assert b"accept: */*" in seen[0]
    assert b"h2c" not in seen[0] and b"keep-alive" not in seen[0]
    out = await raw(
        server.port,
        f"POST /preview/{port} HTTP/1.1\r\nContent-Length: 3\r\n\r\nabc".encode(),
    )
    assert out.endswith(b"hello abc")
    assert seen[1].startswith(b"POST / HTTP/1.1\r\n")


async def test_preview_falls_back_to_the_next_loopback(
    tmp_path: Path, dev_server: tuple[int, list[bytes]]
) -> None:
    port, _ = dev_server
    r = relay.Relay(make_config(tmp_path, preview_hosts=("256.0.0.1", "127.0.0.1")))
    await r.start()
    try:
        out = await raw(r.port, f"GET /preview/{port}/ HTTP/1.1\r\n\r\n".encode())
        assert out.startswith(b"HTTP/1.1 200 OK")
    finally:
        await r.close()


async def test_preview_response_is_capped(
    server: Any,
    dev_server: tuple[int, list[bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(relay, "PREVIEW_RESPONSE_CAP", 1000)
    monkeypatch.setattr(relay, "READ_CHUNK", 512)
    port, _ = dev_server
    out = await raw(server.port, f"GET /preview/{port}/big HTTP/1.1\r\n\r\n".encode())
    assert len(out) <= 1000


@pytest.mark.parametrize(
    ("request_line", "extra", "status"),
    [
        ("GET /preview/80/ HTTP/1.1", "", 404),
        ("GET /preview/5200/ HTTP/1.1", "", 403),
        ("GET /preview/5173/a b HTTP/1.1", "", 400),
        ("DELETE /preview/5173/ HTTP/1.1", "", 405),
        ("POST /preview/5173/ HTTP/1.1", "Transfer-Encoding: chunked\r\n", 400),
        ("POST /preview/5173/ HTTP/1.1", "Content-Length: x\r\n", 400),
        ("POST /preview/5173/ HTTP/1.1", "Content-Length: 9999999\r\n", 413),
    ],
)
async def test_preview_refusals(
    server: Any, request_line: str, extra: str, status: int
) -> None:
    out = await raw(server.port, f"{request_line}\r\n{extra}\r\n".encode())
    assert out.startswith(f"HTTP/1.1 {status} ".encode())


async def test_preview_with_nothing_listening_is_502(server: Any) -> None:
    port, _ = preview_port(listening=False)
    out = await raw(server.port, f"GET /preview/{port}/ HTTP/1.1\r\n\r\n".encode())
    assert out.startswith(b"HTTP/1.1 502 ")


async def test_each_relay_process_names_itself(tmp_path: Path) -> None:
    first = relay.Relay(make_config(tmp_path))
    second = relay.Relay(make_config(tmp_path))
    assert first.agent.boot != second.agent.boot


async def test_two_clients_at_once_start_one_agent(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The running check and the claim share no await: one child, one generation.
    spawned: list[Any] = []
    original = asyncio.create_subprocess_exec

    async def slow_spawn(*a: Any, **kw: Any) -> Any:
        await asyncio.sleep(0.05)
        proc = await original(*a, **kw)
        spawned.append(proc)
        return proc

    agent = server.agent
    monkeypatch.setattr(relay.asyncio, "create_subprocess_exec", slow_spawn)
    await asyncio.gather(agent.ensure(), agent.ensure(), agent.ensure())
    assert len(spawned) == 1 and agent.generation == 1 and agent.running


async def test_a_start_survives_its_client_being_canceled(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A client dropped while its spawn returns must not leave an orphan child behind
    # for a second start to duplicate: the start is shielded and shared.
    spawned: list[Any] = []
    original = asyncio.create_subprocess_exec

    async def spawn_then_wait(*a: Any, **kw: Any) -> Any:
        proc = await original(*a, **kw)
        spawned.append(proc)
        await asyncio.sleep(0.1)
        return proc

    agent = server.agent
    monkeypatch.setattr(relay.asyncio, "create_subprocess_exec", spawn_then_wait)
    first = asyncio.create_task(agent.ensure())
    while not spawned:
        await asyncio.sleep(0.005)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await agent.ensure()
    assert len(spawned) == 1 and agent.generation == 1 and agent.running


async def test_the_newest_client_wins_in_connect_order(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first client's start is slow; the second, connecting after it, must still win.
    gate = asyncio.Event()
    original = server.agent.ensure
    calls = 0

    async def ensure() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            await gate.wait()
        await original()

    monkeypatch.setattr(server.agent, "ensure", ensure)
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    writer.write(
        b"GET /relay HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + KEY.encode() + b"\r\n\r\n"
    )
    await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    first = Client(reader, writer)
    first.send(b'{"after": 0}')
    while calls < 1:
        await asyncio.sleep(0.005)
    second, _ = await connect(server.port, after=0)
    gate.set()
    # The first, overtaken while starting, is dropped without a hello.
    assert await asyncio.wait_for(first.reader.read(), 5) == b""
    second.send(b'"hi"')
    await second.until(lambda o: "echo" in o)
    second.writer.close()


async def test_a_flood_on_stderr_never_blocks_the_agent(server: Any) -> None:
    client, _ = await connect(server.port)
    client.send(b'"noisy"')
    await client.until(lambda o: o.get("after") == "noisy")
    client.writer.close()


async def test_a_child_holding_stderr_does_not_hold_up_the_exit(server: Any) -> None:
    client, _ = await connect(server.port)
    client.send(b'"orphan"')
    started = asyncio.get_running_loop().time()
    exited = await client.until(lambda o: o.get("relay") == "exit")
    assert exited[2]["code"] == 3
    assert asyncio.get_running_loop().time() - started < relay.ERR_DRAIN_S + 5
    client.writer.close()
