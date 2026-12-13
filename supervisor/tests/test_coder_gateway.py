"""The per-session Coder gateway (deploy/coder/gateway/gateway.py; CODER_SESSIONS_PLAN
§3 step 5).

The gateway holds the session's model token and is the sandbox's only peer, so its
request handling is a security path held at 100%. It is not an installed package; it is
loaded by path, as the image runs it. Everything runs over real loopback sockets against
a fake api and a fake egress: what is pinned is the exact allowlist, the constant
upstream paths, the header scrub, the caps, the lanes, and that the api's response is
drained at full speed whatever the sandbox's read speed.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import socket
import struct
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

GATEWAY_PY = (
    Path(__file__).resolve().parents[2] / "deploy" / "coder" / "gateway" / "gateway.py"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("coder_gateway", GATEWAY_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["coder_gateway"] = module
    spec.loader.exec_module(module)
    return module


gw = _load()

TOKEN = "s3cr3t-" + "x" * 36
SID = "abc123def45"
OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"


def env(**overrides: str) -> dict[str, str]:
    base = {
        "CODER_SID": SID,
        "CODER_MODEL_TOKEN": TOKEN,
        "CODER_API_URL": "http://api:8000",
        "CODER_EGRESS": "coder-egress:3128",
        "CODER_LISTEN_IP": "10.231.0.2",
    }
    base.update(overrides)
    return base


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def read_request(reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
    head = await reader.readuntil(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n"):
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1])
    return head, await reader.readexactly(length)


def reset(writer: asyncio.StreamWriter) -> None:
    """Close with an RST rather than a FIN."""
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    writer.transport.abort()


class Fake:
    """A loopback server whose per-connection behavior each test sets."""

    def __init__(self) -> None:
        self.seen: list[tuple[bytes, bytes]] = []
        self.handler: Any = self.answer_ok
        self.server: asyncio.Server | None = None

    async def answer_ok(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.seen.append(await read_request(reader))
        writer.write(OK)
        await writer.drain()

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            await self.handler(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        assert self.server is not None
        self.server.close()


TEST_LIMITS = {
    "llm_body": 4096,
    "mcp_body": 1024,
    "head_bytes": 2048,
    "max_headers": 16,
    "read_grace_s": 2.0,
    "finish_after_upstream_s": 5.0,
}


class Rig:
    def __init__(self) -> None:
        self.api = Fake()
        self.egress = Fake()
        self.gateway: Any = None

    async def start(self, api_port: int | None = None, **limits: Any) -> Any:
        api = await self.api.start()
        egress = await self.egress.start()
        port = api if api_port is None else api_port
        config = gw.load_config(
            env(
                CODER_API_URL=f"http://127.0.0.1:{port}",
                CODER_EGRESS=f"127.0.0.1:{egress}",
                CODER_LISTEN_IP="127.0.0.1",
            )
        )
        self.gateway = gw.Gateway(config, gw.Limits(**{**TEST_LIMITS, **limits}))
        await self.gateway.start(http_port=0, proxy_port=0)
        return self.gateway

    @property
    def http_port(self) -> int:
        return self.gateway.ports[0]

    @property
    def proxy_port(self) -> int:
        return self.gateway.ports[1]


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    made = Rig()
    yield made
    if made.gateway is not None:
        await made.gateway.close()
    await made.api.stop()
    await made.egress.stop()


async def read_all(reader: asyncio.StreamReader, timeout: float = 10) -> bytes:
    out = bytearray()
    with contextlib.suppress(ConnectionError):
        while chunk := await asyncio.wait_for(reader.read(65536), timeout):
            out += chunk
    return bytes(out)


async def send(port: int, data: bytes, *, eof: bool = False) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    await writer.drain()
    if eof:
        writer.write_eof()
    out = await read_all(reader)
    writer.close()
    return out


async def until(predicate: Callable[[], bool], timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition never held"
        await asyncio.sleep(0.01)


def status(response: bytes) -> int:
    return int(response.split(b" ", 2)[1])


def post(path: str, body: bytes, *extra: str) -> bytes:
    head = [f"POST {path} HTTP/1.1", "Host: gw:8080", f"Content-Length: {len(body)}"]
    return ("\r\n".join([*head, *extra]) + "\r\n\r\n").encode() + body


# --- configuration ---------------------------------------------------------------


def test_config_accepts_the_supervisors_env() -> None:
    config = gw.load_config(env())
    assert (config.api_host, config.api_port) == ("api", 8000)
    assert (config.egress_host, config.egress_port) == ("coder-egress", 3128)
    assert (config.sid, config.model_token, config.listen_ip) == (
        SID,
        TOKEN,
        "10.231.0.2",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"CODER_SID": "ABC123def45"},
        {"CODER_SID": "abc123def4"},
        {"CODER_MODEL_TOKEN": "short"},
        {"CODER_MODEL_TOKEN": "x" * 42 + "/"},
        {"CODER_API_URL": "https://api:8000"},
        {"CODER_API_URL": "http://api:8000/api"},
        {"CODER_API_URL": "http://api"},
        {"CODER_API_URL": "http://api:0"},
        {"CODER_API_URL": "http://api:123456"},
        {"CODER_API_URL": "http://user@api:8000"},
        {"CODER_EGRESS": "coder-egress"},
        {"CODER_EGRESS": "Coder_Egress:3128"},
        {"CODER_LISTEN_IP": "gw"},
        {"CODER_LISTEN_IP": "::1"},
        {"CODER_LISTEN_IP": "0.0.0.0"},
        {"CODER_LISTEN_IP": ""},
    ],
)
def test_config_refuses_anything_else(overrides: dict[str, str]) -> None:
    with pytest.raises(gw.ConfigError):
        gw.load_config(env(**overrides))


def test_main_refuses_to_start_on_a_bad_env() -> None:
    assert gw.main(env(CODER_SID="nope")) == 2


def test_main_runs_the_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Any] = []

    async def fake_run(config: Any) -> None:
        started.append(config)

    monkeypatch.setattr(gw, "run", fake_run)
    assert gw.main(env()) == 0
    assert started[0].sid == SID


async def test_run_serves_until_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gw, "HTTP_PORT", 0)
    monkeypatch.setattr(gw, "PROXY_PORT", 0)
    stop = asyncio.Event()
    task = asyncio.create_task(
        gw.run(gw.load_config(env(CODER_LISTEN_IP="127.0.0.1")), stop)
    )
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 5)


# --- parsing and the allowlist ----------------------------------------------------


@pytest.mark.parametrize(
    ("method", "target", "expected"),
    [
        (
            "POST",
            "/llm/v1/chat/completions",
            ("/api/coder/llm/v1/chat/completions", "llm"),
        ),
        ("GET", "/llm/v1/models", ("/api/coder/llm/v1/models", "llm")),
        ("POST", "/mcp", ("/api/coder/mcp", "mcp")),
        ("GET", "/mcp", ("/api/coder/mcp", "mcp_stream")),
    ],
)
def test_route_maps_the_allowlist_onto_constant_paths(
    method: str, target: str, expected: tuple[str, str]
) -> None:
    assert gw.route_for(method, target) == expected


@pytest.mark.parametrize(
    ("method", "target", "code"),
    [
        ("POST", "/llm/v1/chat/completions/", 404),
        ("POST", "/llm/v1/chat/completions?x=1", 400),
        ("GET", "/llm/v1/models?", 400),
        ("GET", "/mcp#frag", 400),
        ("POST", "/llm/v1/./chat/completions", 400),
        ("POST", "/llm/v1/../v1/chat/completions", 400),
        ("GET", "/mcp/..", 400),
        ("POST", "/llm/v1/chat/completions%2E", 400),
        ("POST", "/llm%2fv1/chat/completions", 400),
        ("POST", "/llm%5Cv1", 400),
        ("POST", "/llm\\v1/chat/completions", 400),
        ("GET", "http://api:8000/api/coder/mcp", 400),
        ("GET", "*", 400),
        ("GET", "/relay", 404),
        ("GET", "/pty", 404),
        ("GET", "/preview/5173/", 404),
        ("GET", "/api/coder/mcp", 404),
        ("GET", "//mcp", 404),
        ("GET", "/llm/v1/chat/completions", 405),
        ("DELETE", "/mcp", 405),
        ("POST", "/llm/v1/models", 405),
    ],
)
def test_route_refuses_everything_else(method: str, target: str, code: int) -> None:
    with pytest.raises(gw.HttpError) as caught:
        gw.route_for(method, target)
    assert caught.value.status == code


def test_parse_head_reads_a_clean_request() -> None:
    request = gw.parse_head(b"GET /mcp HTTP/1.1\r\nA:  b \r\nC:\r\n\r\n", gw.Limits())
    assert (request.method, request.target, request.headers) == (
        "GET",
        "/mcp",
        [("A", "b"), ("C", "")],
    )


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"GET /mcp\r\n\r\n", 400),
        (b"GET  /mcp HTTP/1.1\r\n\r\n", 400),
        (b"GET /mcp HTTP/2.0\r\n\r\n", 400),
        (b"G(T /mcp HTTP/1.1\r\n\r\n", 400),
        (b"GET /mcp\x00 HTTP/1.1\r\n\r\n", 400),
        (b"GET /mcp HTTP/1.1\r\nNoColon\r\n\r\n", 400),
        (b"GET /mcp HTTP/1.1\r\nA: b\r\n folded\r\n\r\n", 400),
        (b"GET /mcp HTTP/1.1\r\nA : b\r\n\r\n", 400),
        (b"GET /mcp HTTP/1.1\r\nA: b\nX: y\r\n\r\n", 400),
        (b"GET /mcp HTTP/1.1\r\nA: b\x00\r\n\r\n", 400),
        (b"GET /mcp HTTP/1.1\r\n" + b"A: b\r\n" * 65 + b"\r\n", 431),
    ],
)
def test_parse_head_refuses_what_a_lenient_parser_might_misread(
    raw: bytes, code: int
) -> None:
    with pytest.raises(gw.HttpError) as caught:
        gw.parse_head(raw, gw.Limits())
    assert caught.value.status == code


def test_forward_headers_drops_credentials_forwarding_and_framing() -> None:
    kept = gw.forward_headers(
        [
            ("Authorization", "Bearer sandbox"),
            ("Cookie", "a=b"),
            ("X-Real-IP", "1.2.3.4"),
            ("X-Forwarded-For", "1.2.3.4"),
            ("x-forwarded-host", "evil"),
            ("X-JBrain-Debug", "1"),
            ("X-Coder-Hold", "busy"),
            ("Forwarded", "for=1.2.3.4"),
            ("Proxy-Authorization", "x"),
            ("Host", "evil"),
            ("Transfer-Encoding", "chunked"),
            ("Connection", "keep-alive"),
            ("Content-Type", "application/json"),
            ("Accept", "text/event-stream"),
            ("Mcp-Session-Id", "abc"),
        ]
    )
    assert kept == [
        ("Content-Type", "application/json"),
        ("Accept", "text/event-stream"),
        ("Mcp-Session-Id", "abc"),
    ]


# --- :8080 against a fake api ------------------------------------------------------


async def test_completion_is_forwarded_with_the_bearer_and_no_sandbox_headers(
    rig: Rig,
) -> None:
    await rig.start()
    body = b'{"model":"m","messages":[]}'
    response = await send(
        rig.http_port,
        post(
            "/llm/v1/chat/completions",
            body,
            "Authorization: Bearer stolen",
            "Cookie: session=1",
            "X-Forwarded-For: 10.0.0.1",
            "X-Real-IP: 10.0.0.1",
            "X-JBrain-Owner: 1",
            "Content-Type: application/json",
        ),
    )
    assert response == OK
    head, forwarded = rig.api.seen[0]
    lines = head.decode().split("\r\n")
    assert lines[0] == "POST /api/coder/llm/v1/chat/completions HTTP/1.1"
    assert f"Authorization: Bearer {TOKEN}" in lines
    assert "Content-Type: application/json" in lines
    assert f"Content-Length: {len(body)}" in lines
    assert "Connection: close" in lines
    lowered = head.lower()
    for leaked in (b"stolen", b"cookie", b"x-forwarded", b"x-real-ip", b"x-jbrain"):
        assert leaked not in lowered
    assert lowered.count(b"authorization") == 1
    assert forwarded == body


@pytest.mark.parametrize(
    ("request_line", "upstream"),
    [
        ("GET /llm/v1/models", "GET /api/coder/llm/v1/models HTTP/1.1"),
        ("GET /mcp", "GET /api/coder/mcp HTTP/1.1"),
    ],
)
async def test_gets_map_onto_constant_paths(
    rig: Rig, request_line: str, upstream: str
) -> None:
    await rig.start()
    raw = f"{request_line} HTTP/1.1\r\nContent-Length: 0\r\n\r\n".encode()
    assert await send(rig.http_port, raw) == OK
    head, _ = rig.api.seen[0]
    assert head.decode().split("\r\n")[0] == upstream
    assert b"content-length" not in head.lower()


async def test_post_without_a_body_forwards_an_empty_one(rig: Rig) -> None:
    await rig.start()
    assert await send(rig.http_port, b"POST /mcp HTTP/1.1\r\n\r\n") == OK
    assert b"Content-Length: 0\r\n" in rig.api.seen[0][0]


async def test_chunked_body_is_decoded_and_trailers_dropped(rig: Rig) -> None:
    await rig.start()
    raw = (
        b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n"
        b"5;ext=1\r\nhello\r\n6\r\n world\r\n0\r\nX-Trailer: evil\r\n\r\n"
    )
    assert await send(rig.http_port, raw) == OK
    head, body = rig.api.seen[0]
    assert body == b"hello world"
    assert b"Content-Length: 11\r\n" in head
    assert b"chunked" not in head and b"X-Trailer" not in head


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"GET /mcp HTTP/1.1\r\nContent-Length: 3\r\n\r\nabc", 400),
        (b"GET /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n", 400),
        (
            b"POST /mcp HTTP/1.1\r\nContent-Length: 1\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n",
            400,
        ),
        (b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: gzip, chunked\r\n\r\n", 400),
        (b"POST /mcp HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\na", 400),
        (b"POST /mcp HTTP/1.1\r\nContent-Length: -1\r\n\r\n", 400),
        (b"POST /mcp HTTP/1.1\r\nContent-Length: 1025\r\n\r\n", 413),
        (b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n", 400),
        (b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1\r\naXY", 400),
        (
            b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n"
            + b"200\r\n"
            + b"a" * 512
            + b"\r\n"
            + b"201\r\n",
            413,
        ),
        (
            b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n" + b"1" * 3000,
            400,
        ),
        (
            b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n"
            + b"T" * 3000,
            400,
        ),
        (b"POST /mcp HTTP/1.1\r\nExpect: something\r\n\r\n", 417),
        (b"GET /secret HTTP/1.1\r\n\r\n", 404),
        (b"GET /mcp HTTP/1.1\r\n" + b"A: " + b"b" * 3000 + b"\r\n\r\n", 431),
    ],
)
async def test_framing_and_caps_are_refused_before_the_api_sees_anything(
    rig: Rig, raw: bytes, code: int
) -> None:
    await rig.start()
    response = await send(rig.http_port, raw)
    assert status(response) == code
    assert b"Connection: close" in response
    assert rig.api.seen == []


LLM = b"POST /llm/v1/chat/completions HTTP/1.1\r\n"


@pytest.mark.parametrize(
    "raw",
    [
        # Read and dropped, so the client gets the answer while it sends.
        LLM + b"Content-Length: 4097\r\n\r\n" + b"x" * 4097,
        # The client gives up part way: answered all the same.
        LLM + b"Content-Length: 5000\r\n\r\n" + b"x" * 10,
        # Too large to drain: answered at once.
        LLM + b"Content-Length: 16385\r\n\r\n",
        # Chunked past the cap.
        LLM + b"Transfer-Encoding: chunked\r\n\r\n1001\r\n" + b"x" * 4097,
    ],
)
async def test_an_over_cap_completion_is_a_context_overflow(
    rig: Rig, raw: bytes
) -> None:
    await rig.start(body_timeout_s=0.5)
    response = await send(rig.http_port, raw, eof=True)
    assert status(response) == 400
    error = json.loads(response.split(b"\r\n\r\n", 1)[1])["error"]
    # OpenAI's overflow shape: OpenCode compacts the history instead of resending it.
    assert error["code"] == "context_length_exceeded"
    assert error["message"] == gw.OVERFLOW_DETAIL
    assert rig.api.seen == []


async def test_expect_continue_gets_a_100_before_the_body(rig: Rig) -> None:
    await rig.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", rig.http_port)
    writer.write(
        b"POST /mcp HTTP/1.1\r\nExpect: 100-continue\r\nContent-Length: 2\r\n\r\n"
    )
    await writer.drain()
    assert await reader.readuntil(b"\r\n\r\n") == b"HTTP/1.1 100 Continue\r\n\r\n"
    writer.write(b"{}")
    assert await read_all(reader) == OK
    writer.close()
    assert rig.api.seen[0][1] == b"{}"
    assert b"expect" not in rig.api.seen[0][0].lower()


async def test_slow_head_and_slow_body_time_out(rig: Rig) -> None:
    await rig.start(head_timeout_s=0.2, body_timeout_s=0.2)
    assert status(await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n")) == 408
    raw = b"POST /mcp HTTP/1.1\r\nContent-Length: 10\r\n\r\nabc"
    assert status(await send(rig.http_port, raw)) == 408
    chunked = b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nab"
    assert status(await send(rig.http_port, chunked)) == 408


async def test_a_client_that_hangs_up_mid_head_gets_nothing(rig: Rig) -> None:
    await rig.start()
    assert await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n", eof=True) == b""


async def test_connection_cap_closes_extra_connections(rig: Rig) -> None:
    await rig.start(http_conns=1)
    reader, writer = await asyncio.open_connection("127.0.0.1", rig.http_port)
    await until(lambda: rig.gateway.http_conns == 1)
    assert await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n") == b""
    writer.close()
    await until(lambda: rig.gateway.http_conns == 0)
    del reader


async def test_api_unreachable_is_a_502(rig: Rig) -> None:
    await rig.start(api_port=closed_port())
    assert status(await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")) == 502


async def test_api_closing_without_an_answer_is_a_502(rig: Rig) -> None:
    async def silent(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await read_request(reader)

    rig.api.handler = silent
    await rig.start()
    assert status(await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")) == 502


async def test_large_response_is_relayed_byte_for_byte(rig: Rig) -> None:
    payload = bytes(range(256)) * 8192  # 2 MiB

    async def big(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await read_request(reader)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n" + payload)
        await writer.drain()

    rig.api.handler = big
    await rig.start()
    response = await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")
    assert response == b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n" + payload


async def test_response_over_the_cap_is_cut(rig: Rig) -> None:
    async def huge(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await read_request(reader)
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 100_000)
        await writer.drain()

    rig.api.handler = huge
    await rig.start(response_cap=10_000, chunk=1024)
    response = await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")
    assert response.startswith(b"HTTP/1.1 200 OK") and len(response) <= 10_000


async def test_a_response_with_no_head_is_a_502(rig: Rig) -> None:
    async def headless(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await read_request(reader)
        writer.write(b"x" * 100_000)
        await writer.drain()

    rig.api.handler = headless
    await rig.start()
    assert status(await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")) == 502


async def test_api_reset_mid_response_ends_the_relay(rig: Rig) -> None:
    async def partial(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await read_request(reader)
        writer.write(b"HTTP/1.1 200 OK\r\n\r\npartial")
        await writer.drain()
        await asyncio.sleep(0.1)
        reset(writer)

    rig.api.handler = partial
    await rig.start()
    response = await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")
    assert response.startswith(b"HTTP/1.1 200 OK\r\n\r\npartial")


async def test_api_is_drained_at_full_speed_and_a_stalled_sandbox_is_cut(
    rig: Rig,
) -> None:
    """The api's stream ends when the api is done, not when the sandbox has read it."""
    size = 4 * 1024 * 1024
    api_done = asyncio.Event()

    async def big(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await read_request(reader)
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n" + b"y" * size)
        await writer.drain()
        writer.close()
        api_done.set()

    rig.api.handler = big
    await rig.start(
        chunk=16384,
        send_buffer=4096,
        min_read_rate=1024 * 1024,
        read_grace_s=0.3,
        finish_after_upstream_s=0.5,
    )
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.setblocking(False)
    await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", rig.http_port))
    reader, writer = await asyncio.open_connection(sock=sock)
    writer.write(b"GET /mcp HTTP/1.1\r\n\r\n")
    await writer.drain()
    # The sandbox reads nothing; the api still finishes promptly.
    await asyncio.wait_for(api_done.wait(), 3)
    await asyncio.sleep(1.5)
    received = await read_all(reader)
    writer.close()
    assert 0 < len(received) < size


async def test_a_slow_reader_is_cut_even_while_the_api_still_streams(rig: Rig) -> None:
    stop = asyncio.Event()

    async def endless(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await read_request(reader)
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        while not stop.is_set():
            writer.write(b"z" * 65536)
            await writer.drain()
            await asyncio.sleep(0.01)

    rig.api.handler = endless
    await rig.start(
        chunk=16384, send_buffer=4096, min_read_rate=1024 * 1024, read_grace_s=0.3
    )
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.setblocking(False)
    await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", rig.http_port))
    reader, writer = await asyncio.open_connection(sock=sock)
    writer.write(b"GET /mcp HTTP/1.1\r\n\r\n")
    await writer.drain()
    await until(lambda: rig.gateway.lanes["mcp_stream"].count == 1)
    # Never reading: cut within a chunk or two of the kernel buffers filling.
    await until(lambda: rig.gateway.lanes["mcp_stream"].count == 0)
    stop.set()
    assert (await read_all(reader)).startswith(b"HTTP/1.1 200 OK")
    writer.close()


async def test_lane_allows_one_in_flight_four_waiting_then_429(rig: Rig) -> None:
    release = asyncio.Event()

    async def held(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        rig.api.seen.append(await read_request(reader))
        await release.wait()
        writer.write(OK)
        await writer.drain()

    rig.api.handler = held
    await rig.start()
    lane = rig.gateway.lanes["llm"]
    raw = post("/llm/v1/chat/completions", b"{}")
    clients = []
    for n in range(1, 6):
        clients.append(asyncio.create_task(send(rig.http_port, raw)))
        await until(lambda n=n: lane.count == n)
    await until(lambda: len(rig.api.seen) == 1)
    refused = await send(rig.http_port, raw)
    assert status(refused) == 429
    # Listing models shares the /llm lane.
    assert (
        status(await send(rig.http_port, b"GET /llm/v1/models HTTP/1.1\r\n\r\n")) == 429
    )
    release.set()
    assert await asyncio.gather(*clients) == [OK] * 5
    assert len(rig.api.seen) == 5
    assert lane.count == 0


async def test_sse_stream_is_capped_at_one_and_freed_when_the_sandbox_leaves(
    rig: Rig,
) -> None:
    upstream_closed = asyncio.Event()

    async def stream(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await read_request(reader)
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n: hi\n\n"
        )
        await writer.drain()
        await reader.read()
        upstream_closed.set()

    rig.api.handler = stream
    await rig.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", rig.http_port)
    writer.write(b"GET /mcp HTTP/1.1\r\nAccept: text/event-stream\r\n\r\n")
    await writer.drain()
    assert (await reader.readuntil(b": hi\n\n")).startswith(b"HTTP/1.1 200 OK")
    assert status(await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")) == 429
    # POSTs to /mcp are their own lane.
    rig.api.handler = rig.api.answer_ok
    assert await send(rig.http_port, b"POST /mcp HTTP/1.1\r\n\r\n") == OK
    rig.api.handler = stream
    writer.close()
    await asyncio.wait_for(upstream_closed.wait(), 5)
    await until(lambda: rig.gateway.lanes["mcp_stream"].count == 0)


async def test_bytes_after_the_request_past_the_allowance_end_it(rig: Rig) -> None:
    async def slow(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await read_request(reader)
        await asyncio.sleep(10)

    rig.api.handler = slow
    await rig.start(trailing_bytes=100)
    reader, writer = await asyncio.open_connection("127.0.0.1", rig.http_port)
    writer.write(b"GET /mcp HTTP/1.1\r\n\r\n")
    await until(lambda: rig.gateway.lanes["mcp_stream"].count == 1)
    writer.write(b"x" * 50)
    await writer.drain()
    await asyncio.sleep(0.1)
    assert rig.gateway.lanes["mcp_stream"].count == 1
    writer.write(b"x" * 100)
    await writer.drain()
    assert await read_all(reader) == b""
    await until(lambda: rig.gateway.lanes["mcp_stream"].count == 0)
    writer.close()


# --- :3128 against a fake egress ----------------------------------------------------


async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    data = await reader.read()
    writer.write(b"ECHO:" + data)
    await writer.drain()


@pytest.mark.parametrize(
    "first_line",
    [
        b"CONNECT github.com:443 HTTP/1.1\r\n",
        b"CONNECT 203.0.113.7:443 HTTP/1.1\r\n",
        b"GET http://registry.npmjs.org/x HTTP/1.1\r\n",
        b"GET cache_object://localhost/info HTTP/1.0\n",
    ],
)
async def test_proxy_passes_requests_to_egress_untouched(
    rig: Rig, first_line: bytes
) -> None:
    rig.egress.handler = echo
    await rig.start()
    rest = b"Host: github.com:443\r\nAuthorization: Basic x\r\n\r\nclienthello"
    response = await send(rig.proxy_port, first_line + rest, eof=True)
    assert response == b"ECHO:" + first_line + rest


@pytest.mark.parametrize(
    "first_line",
    [
        b"GET / HTTP/1.1\r\n",
        b"CONNECT github.com HTTP/1.1\r\n",
        b"CONNECT http://github.com:443 HTTP/1.1\r\n",
        b"GET http://x/ HTTP/2\r\n",
        b"get http://x/ HTTP/1.1\r\n",
        b"\x16\x03\x01\x00\xa5\x01\x00\x00\xa1\n",
        pytest.param(b"A" * 3000 + b"\n", id="overlong"),
    ],
)
async def test_proxy_refuses_what_is_not_a_proxy_request(
    rig: Rig, first_line: bytes
) -> None:
    rig.egress.handler = echo
    await rig.start()
    assert status(await send(rig.proxy_port, first_line + b"\r\n")) == 400
    assert rig.egress.seen == []


async def test_proxy_egress_unreachable_is_a_502(rig: Rig) -> None:
    await rig.start()
    rig.gateway.config = gw.Config(
        SID, TOKEN, "127.0.0.1", 1, "127.0.0.1", closed_port(), "127.0.0.1"
    )
    response = await send(rig.proxy_port, b"CONNECT github.com:443 HTTP/1.1\r\n\r\n")
    assert status(response) == 502


async def test_proxy_egress_reset_ends_both_sides(rig: Rig) -> None:
    async def rst(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\n")
        reset(writer)

    rig.egress.handler = rst
    await rig.start()
    response = await send(rig.proxy_port, b"CONNECT github.com:443 HTTP/1.1\r\n\r\n")
    assert response == b""
    await until(lambda: rig.gateway.proxy_conns == 0)


async def test_proxy_silent_client_times_out_and_eof_is_quiet(rig: Rig) -> None:
    await rig.start(head_timeout_s=0.2)
    assert await send(rig.proxy_port, b"CONNECT") == b""
    assert await send(rig.proxy_port, b"CONNECT", eof=True) == b""


async def test_proxy_connection_cap(rig: Rig) -> None:
    await rig.start(proxy_conns=1)
    _, writer = await asyncio.open_connection("127.0.0.1", rig.proxy_port)
    await until(lambda: rig.gateway.proxy_conns == 1)
    response = await send(rig.proxy_port, b"CONNECT github.com:443 HTTP/1.1\r\n\r\n")
    assert status(response) == 503
    writer.close()
    await until(lambda: rig.gateway.proxy_conns == 0)


async def test_proxy_caps_uploads_per_session_but_not_downloads(rig: Rig) -> None:
    payload = b"u" * 60_000

    async def sink(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()
        writer.write(b"d" * 200_000)
        await writer.drain()

    rig.egress.handler = sink
    await rig.start(upload_rate=100_000, upload_burst=10_000)
    head = b"CONNECT github.com:443 HTTP/1.1\r\n\r\n"
    started = time.monotonic()
    response = await send(rig.proxy_port, head + payload, eof=True)
    elapsed = time.monotonic() - started
    assert response == b"d" * 200_000
    # ~50 KB over the burst at 100 KB/s: about half a second, while the 200 KB answer
    # back comes uncapped.
    assert 0.4 < elapsed < 3


async def test_upload_throttle_is_shared_by_concurrent_takers() -> None:
    throttle = gw.Throttle(rate=100_000, burst=0)
    started = time.monotonic()
    await asyncio.gather(throttle.take(20_000), throttle.take(20_000))
    # Two takers draw from one bucket: the second waits for the first's bytes too.
    assert time.monotonic() - started >= 0.35
