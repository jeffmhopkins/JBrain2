"""The gateway's coder_core listener (CODER_SESSIONS_PLAN §3 step 5, C2).

The api's only way into a session: the relay secret is checked before anything else
and never forwarded, `/relay/cmd` reaches the relay's one-shot `/cmd`, and `/pty` is a
WebSocket relayed frame by frame under a frame cap, a per-session byte rate and a
socket cap. A security path at 100%, over real loopback sockets against a fake relay.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import os
import time
from typing import TYPE_CHECKING, Any

import pytest

from tests.test_coder_gateway import (
    TEST_LIMITS,
    Fake,
    closed_port,
    env,
    gw,
    read_all,
    read_request,
    status,
    until,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

RELAY = "R" * 42 + "_"
KEY = "dGhlIHNhbXBsZSBub25jZQ=="


def core_env(**overrides: str) -> dict[str, str]:
    core = {
        "CODER_RELAY_SECRET": RELAY,
        "CODER_SANDBOX_IP": "10.231.0.3",
        "CODER_CORE_IP": "10.230.0.40",
    }
    return env(**{**core, **overrides})


def frame(payload: bytes, *, masked: bool = True, width: int = 0) -> bytes:
    """A binary frame; `width` forces the 16- or 64-bit length form."""
    size = len(payload)
    mask_bit = 0x80 if masked else 0
    if width == 0 and size < 126:
        head = bytes([0x82, mask_bit | size])
    elif width in (0, 2) and size < 65536:
        head = bytes([0x82, mask_bit | 126]) + size.to_bytes(2, "big")
    else:
        head = bytes([0x82, mask_bit | 127]) + size.to_bytes(8, "big")
    if not masked:
        return head + payload
    mask = os.urandom(4)
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def upgrade(*extra: str, key: str = KEY, secret: str | None = RELAY) -> bytes:
    lines = [
        "GET /pty HTTP/1.1",
        "Host: 10.230.0.40:8090",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
        "Sec-WebSocket-Extensions: permessage-deflate",
        "Cookie: owner=1",
        *extra,
    ]
    if secret is not None:
        lines.append(f"X-Coder-Relay: {secret}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


def cmd(body: bytes, *extra: str, secret: str | None = RELAY) -> bytes:
    lines = ["POST /relay/cmd HTTP/1.1", "Host: gw", f"Content-Length: {len(body)}"]
    if secret is not None:
        lines.append(f"X-Coder-Relay: {secret}")
    return ("\r\n".join([*lines, *extra]) + "\r\n\r\n").encode() + body


def upload(body: bytes, *extra: str, secret: str | None = RELAY) -> bytes:
    lines = ["POST /relay/upload HTTP/1.1", "Host: gw", f"Content-Length: {len(body)}"]
    if secret is not None:
        lines.append(f"X-Coder-Relay: {secret}")
    return ("\r\n".join([*lines, *extra]) + "\r\n\r\n").encode() + body


def cut(secret: str | None = RELAY) -> bytes:
    lines = ["POST /egress/cut HTTP/1.1", "Host: gw", "Content-Length: 0"]
    if secret is not None:
        lines.append(f"X-Coder-Relay: {secret}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


class Relay(Fake):
    """The sandbox's coder-relay: answers /cmd, upgrades /pty and echoes frames."""

    def __init__(self) -> None:
        super().__init__()
        self.heads: list[bytes] = []
        self.frames: list[bytes] = []
        self.closed = asyncio.Event()
        self.send_after_upgrade = b""
        self.handler = self.pty

    async def pty(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.heads.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(
            b"HTTP/1.1 101 Switching Protocols\r\nX-Evil: 1\r\n\r\n"
            + self.send_after_upgrade
        )
        await writer.drain()
        try:
            while True:
                head = await reader.readexactly(2)
                size = head[1] & 0x7F
                ext = b""
                if size == 126:
                    ext = await reader.readexactly(2)
                elif size == 127:
                    ext = await reader.readexactly(8)
                if ext:
                    size = int.from_bytes(ext, "big")
                mask = await reader.readexactly(4)
                data = await reader.readexactly(size)
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                self.frames.append(payload)
                writer.write(frame(payload, masked=False))
                await writer.drain()
        finally:
            self.closed.set()


class CoreRig:
    def __init__(self) -> None:
        self.relay = Relay()
        self.gateway: Any = None

    async def start(
        self, relay_port: int | None = None, *, desktop: bool = False, **limits: Any
    ) -> Any:
        port = await self.relay.start()
        config = gw.load_config(
            env(
                CODER_LISTEN_IP="127.0.0.1",
                CODER_RELAY_SECRET=RELAY,
                CODER_SANDBOX_IP="127.0.0.1",
                CODER_CORE_IP="127.0.0.1",
            )
        )
        config = dataclasses.replace(
            config,
            relay_port=port if relay_port is None else relay_port,
            desktop=desktop,
        )
        self.gateway = gw.Gateway(config, gw.Limits(**{**TEST_LIMITS, **limits}))
        await self.gateway.start(http_port=0, proxy_port=0, core_port=0)
        return self.gateway

    @property
    def port(self) -> int:
        return self.gateway.core_port


@pytest.fixture
async def rig() -> AsyncIterator[CoreRig]:
    made = CoreRig()
    yield made
    if made.gateway is not None:
        await made.gateway.close()
    await made.relay.stop()


async def exchange(port: int, data: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    await writer.drain()
    out = await read_all(reader)
    writer.close()
    return out


async def open_pty(
    port: int,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(upgrade())
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    return reader, writer, head


async def read_frame(reader: asyncio.StreamReader) -> bytes:
    head = await asyncio.wait_for(reader.readexactly(2), 5)
    size = head[1] & 0x7F
    if size == 126:
        size = int.from_bytes(await reader.readexactly(2), "big")
    elif size == 127:
        size = int.from_bytes(await reader.readexactly(8), "big")
    return await asyncio.wait_for(reader.readexactly(size), 5)


# --- configuration ---------------------------------------------------------------


def test_a_session_gateway_gets_its_core_inputs() -> None:
    config = gw.load_config(core_env())
    assert (config.relay_secret, config.sandbox_ip, config.core_ip) == (
        RELAY,
        "10.231.0.3",
        "10.230.0.40",
    )
    assert config.relay_port == 7000


def test_a_desktop_gateway_takes_larger_completions_with_fewer_waiting() -> None:
    plain = gw.Gateway(gw.load_config(core_env()))
    assert plain.config.desktop is False and plain.llm_body == 8 * 1024 * 1024
    desktop = gw.Gateway(gw.load_config(core_env(CODER_DESKTOP="1")))
    assert desktop.config.desktop is True and desktop.llm_body == 24 * 1024 * 1024
    # 1 in flight + 2 waiting: the bodies held stay well inside the gateway's 256 MB.
    assert desktop.lanes["llm"]._cap == 3  # pyright: ignore[reportPrivateUsage]
    assert desktop.lanes["mcp"]._cap == plain.lanes["mcp"]._cap  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("value", ["0", "yes", "true", " 1"])
def test_a_malformed_desktop_switch_refuses_to_start(value: str) -> None:
    with pytest.raises(gw.ConfigError, match="CODER_DESKTOP"):
        gw.load_config(core_env(CODER_DESKTOP=value))


def test_a_smoke_gateway_has_no_core_listener() -> None:
    config = gw.load_config(env())
    assert (config.relay_secret, config.sandbox_ip, config.core_ip) == (
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"CODER_RELAY_SECRET": "short"},
        {"CODER_RELAY_SECRET": "x" * 42 + "="},
        {"CODER_SANDBOX_IP": "sandbox"},
        {"CODER_SANDBOX_IP": "0.0.0.0"},
        {"CODER_CORE_IP": "::1"},
        {"CODER_CORE_IP": "0.0.0.0"},
    ],
)
def test_core_config_refuses_anything_else(overrides: dict[str, str]) -> None:
    with pytest.raises(gw.ConfigError):
        gw.load_config(core_env(**overrides))


@pytest.mark.parametrize(
    "name", ["CODER_RELAY_SECRET", "CODER_SANDBOX_IP", "CODER_CORE_IP"]
)
def test_half_a_core_config_refuses_to_start(name: str) -> None:
    partial = core_env()
    del partial[name]
    with pytest.raises(gw.ConfigError, match="go together"):
        gw.load_config(partial)


# --- the allowlist, the scrub, the secret ----------------------------------------


@pytest.mark.parametrize(
    ("method", "target", "expected"),
    [
        ("POST", "/relay/cmd", "cmd"),
        ("POST", "/relay/upload", "upload"),
        ("POST", "/relay/desktop", "desktop"),
        ("GET", "/pty", "pty"),
        ("GET", "/relay", "relay"),
        ("POST", "/egress/cut", "cut"),
        ("GET", "/preview/5173", "preview"),
        ("GET", "/preview/5173/index.html", "preview"),
        ("HEAD", "/preview/5199/src/main.ts?import&t=1", "preview"),
        ("POST", "/preview/5180/api/form", "preview"),
    ],
)
def test_core_routes(method: str, target: str, expected: str) -> None:
    assert gw.core_route(method, target) == expected


@pytest.mark.parametrize(
    ("method", "target", "code"),
    [
        ("POST", "/relay", 405),
        ("GET", "/preview/5172/", 404),
        ("GET", "/preview/5200/", 404),
        ("GET", "/preview/80/", 400),
        ("GET", "/preview/51730/", 400),
        ("GET", "/preview5173/", 404),
        ("DELETE", "/preview/5173/", 405),
        ("GET", "/preview/5173/a/../../pty", 400),
        ("GET", "/preview/5173/./x", 400),
        ("GET", "/preview/5173/%2e%2e/x", 400),
        ("GET", "/preview/5173/a%2Fb", 400),
        ("GET", "/preview/5173/a\\b", 400),
        ("GET", "/preview/5173/x#frag", 400),
        ("GET", "/preview/5173/a\x00b", 400),
        ("GET", "/relay/cmd", 405),
        ("GET", "/relay/upload", 405),
        ("GET", "/relay/desktop", 405),
        ("POST", "/pty", 405),
        ("GET", "/egress/cut", 405),
        ("POST", "/egress", 404),
        ("GET", "/pty?cols=80", 400),
        ("GET", "/relay/%2e%2e/cmd", 400),
        ("GET", "/relay/../pty", 400),
    ],
)
def test_core_route_refuses_everything_else(
    method: str, target: str, code: int
) -> None:
    with pytest.raises(gw.HttpError) as info:
        gw.core_route(method, target)
    assert info.value.status == code


def test_core_headers_drop_credentials_identity_and_the_secret() -> None:
    headers = [
        ("Content-Type", "application/json"),
        ("Cookie", "a=b"),
        ("Authorization", "Bearer x"),
        ("Referer", "https://owner.example.com/"),
        ("X-Real-IP", "1.2.3.4"),
        ("X-Forwarded-For", "1.2.3.4"),
        ("CF-Connecting-IP", "1.2.3.4"),
        ("Cf-Ray", "abc"),
        ("X-JBrain-User", "owner"),
        ("X-Coder-Relay", RELAY),
        ("Sec-WebSocket-Extensions", "permessage-deflate"),
        ("Connection", "Upgrade"),
        ("Upgrade", "websocket"),
        ("Accept", "*/*"),
    ]
    assert gw.core_forward_headers(headers) == [
        ("Content-Type", "application/json"),
        ("Accept", "*/*"),
    ]


@pytest.mark.parametrize(
    ("headers", "ok"),
    [
        ([("X-Coder-Relay", RELAY)], True),
        ([("x-coder-relay", RELAY)], True),
        ([], False),
        ([("X-Coder-Relay", RELAY[:-1] + "A")], False),
        ([("X-Coder-Relay", "")], False),
        ([("X-Coder-Relay", RELAY), ("X-Coder-Relay", RELAY)], False),
        ([("X-Coder-Relay", "é" * 43)], False),
    ],
)
def test_relay_secret_check(headers: list[tuple[str, str]], ok: bool) -> None:
    assert gw.relay_secret_ok(headers, RELAY) is ok


def test_ws_accept_is_rfc_6455s() -> None:
    assert gw.ws_accept(KEY) == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


# --- live: the secret and /relay/cmd ----------------------------------------------


async def test_no_core_listener_without_its_config() -> None:
    gateway = gw.Gateway(gw.load_config(env(CODER_LISTEN_IP="127.0.0.1")))
    await gateway.start(http_port=0, proxy_port=0)
    try:
        assert gateway.core_port is None
    finally:
        await gateway.close()


@pytest.mark.parametrize("secret", [None, "W" * 43, ""], ids=["none", "wrong", "empty"])
@pytest.mark.parametrize(
    "request_bytes",
    [
        lambda s: cmd(b"{}", secret=s),
        lambda s: upload(b"x", secret=s),
        lambda s: upgrade(secret=s),
        lambda s: cut(secret=s),
        lambda s: (
            f"GET /relay HTTP/1.1\r\n{f'X-Coder-Relay: {s}' if s else 'A: b'}\r\n\r\n"
        ).encode(),
    ],
    ids=["cmd", "upload", "pty", "cut", "c3-path"],
)
async def test_a_missing_or_wrong_secret_is_401_and_never_forwarded(
    rig: CoreRig, secret: str | None, request_bytes: Any
) -> None:
    await rig.start()
    response = await exchange(rig.port, request_bytes(secret))
    assert status(response) == 401
    assert rig.relay.heads == [] and rig.relay.seen == []


async def test_an_upload_reaches_the_relay_with_its_name(rig: CoreRig) -> None:
    await rig.start()
    rig.relay.handler = rig.relay.answer_ok
    body = b"\x89PNG" + b"\x00" * 2000
    response = await exchange(rig.port, upload(body, "X-Upload-Name: c2hvdC5wbmc"))
    assert status(response) == 200 and response.endswith(b"ok")
    head, got = rig.relay.seen[0]
    assert got == body
    assert head.startswith(b"POST /upload HTTP/1.1\r\n")
    assert b"X-Upload-Name: c2hvdC5wbmc\r\n" in head
    assert RELAY.encode() not in head


async def test_an_upload_over_the_cap_is_refused_unread(rig: CoreRig) -> None:
    await rig.start(upload_body=10)
    response = await exchange(rig.port, upload(b"x" * 11))
    assert status(response) == 413
    assert rig.relay.seen == []


def desktop_call(body: bytes, secret: str | None = RELAY) -> bytes:
    return cmd(body, secret=secret).replace(
        b"POST /relay/cmd ", b"POST /relay/desktop "
    )


async def test_a_desktop_call_reaches_the_relay_without_the_secret(
    rig: CoreRig,
) -> None:
    await rig.start(desktop=True)
    rig.relay.handler = rig.relay.answer_ok
    body = b'{"tool":"screenshot"}'
    response = await exchange(rig.port, desktop_call(body))
    assert status(response) == 200 and response.endswith(b"ok")
    head, got = rig.relay.seen[0]
    assert got == body
    assert head.startswith(b"POST /desktop HTTP/1.1\r\n")
    assert RELAY.encode() not in head


async def test_a_desktop_call_is_not_found_without_the_desktop(rig: CoreRig) -> None:
    await rig.start()
    response = await exchange(rig.port, desktop_call(b"{}"))
    assert status(response) == 404
    assert rig.relay.seen == []


async def test_a_desktop_call_needs_the_secret(rig: CoreRig) -> None:
    await rig.start(desktop=True)
    response = await exchange(rig.port, desktop_call(b"{}", secret=None))
    assert status(response) == 401
    assert rig.relay.seen == []


async def test_a_desktop_call_over_the_cap_is_refused_unread(rig: CoreRig) -> None:
    await rig.start(desktop=True, cmd_body=10)
    response = await exchange(rig.port, desktop_call(b"x" * 11))
    assert status(response) == 413
    assert rig.relay.seen == []


async def test_cmd_is_forwarded_to_the_relay_without_the_secret(rig: CoreRig) -> None:
    await rig.start()
    rig.relay.handler = rig.relay.answer_ok
    body = b'{"argv":["git","clone"]}'
    response = await exchange(
        rig.port,
        cmd(
            body,
            "Content-Type: application/json",
            "Cookie: a=b",
            "Referer: https://owner.example.com/",
            "Cf-Connecting-IP: 1.2.3.4",
            "X-Forwarded-For: 1.2.3.4",
        ),
    )
    assert status(response) == 200 and response.endswith(b"ok")
    head, got = rig.relay.seen[0]
    assert got == body
    assert head.startswith(b"POST /cmd HTTP/1.1\r\nHost: 127.0.0.1:")
    lowered = head.lower()
    for banned in (b"x-coder-relay", b"cookie", b"referer", b"cf-", b"x-forwarded"):
        assert banned not in lowered
    assert RELAY.encode() not in head
    assert b"content-type: application/json" in lowered


async def test_cmd_body_over_the_cap_is_refused(rig: CoreRig) -> None:
    await rig.start(cmd_body=16)
    response = await exchange(rig.port, cmd(b"x" * 17))
    assert status(response) == 413 and rig.relay.seen == []


async def test_relay_unreachable_is_a_502(rig: CoreRig) -> None:
    await rig.start(relay_port=closed_port())
    assert status(await exchange(rig.port, cmd(b"{}"))) == 502
    assert status(await exchange(rig.port, upgrade())) == 502


async def test_core_connection_cap(rig: CoreRig) -> None:
    await rig.start(core_conns=1)
    reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
    await until(lambda: rig.gateway.core_conns == 1)
    assert await exchange(rig.port, cmd(b"{}")) == b""
    writer.close()
    await read_all(reader)


async def test_a_client_that_leaves_mid_head_gets_nothing(rig: CoreRig) -> None:
    await rig.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
    writer.write(b"POST /relay/cmd HTTP/1.1\r\n")
    writer.write_eof()
    assert await read_all(reader) == b""
    writer.close()


# --- live: /pty ------------------------------------------------------------------


async def test_pty_upgrades_cleanly_and_relays_frames(rig: CoreRig) -> None:
    await rig.start()
    rig.relay.send_after_upgrade = frame(b"motd", masked=False)
    reader, writer, head = await open_pty(rig.port)
    assert head == (
        b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
        b"Connection: Upgrade\r\n"
        b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n"
    )
    assert await read_frame(reader) == b"motd"
    upstream = rig.relay.heads[0].lower()
    assert upstream.startswith(b"get /pty http/1.1\r\n")
    assert b"sec-websocket-key: " + KEY.lower().encode() in upstream
    assert b"extensions" not in upstream and b"cookie" not in upstream
    assert RELAY.lower().encode() not in upstream
    for payload, width in ((b"ls\n", 0), (b"y" * 300, 0), (b"z" * 10, 8), (b"", 0)):
        writer.write(frame(payload, width=width))
        await writer.drain()
        assert await read_frame(reader) == payload
    writer.close()
    await asyncio.wait_for(rig.relay.closed.wait(), 5)
    await until(lambda: rig.gateway.pty_sockets == 0)


async def test_an_oversized_frame_ends_the_socket_before_it_is_copied(
    rig: CoreRig,
) -> None:
    await rig.start(pty_frame=1024)
    reader, writer, _ = await open_pty(rig.port)
    writer.write(frame(b"a" * 1025))
    await writer.drain()
    assert await read_all(reader, 5) == b""
    await asyncio.wait_for(rig.relay.closed.wait(), 5)
    assert rig.relay.frames == []
    await until(lambda: rig.gateway.pty_sockets == 0)


async def test_an_oversized_frame_from_the_sandbox_is_cut_too(rig: CoreRig) -> None:
    await rig.start(pty_frame=1024)
    rig.relay.send_after_upgrade = frame(b"b" * 4096, masked=False, width=8)
    reader, _, _ = await open_pty(rig.port)
    assert await read_all(reader, 5) == b""


async def test_a_flood_is_held_to_the_sessions_byte_rate(rig: CoreRig) -> None:
    rate = 200_000
    await rig.start(pty_rate=rate, pty_burst=1024, pty_frame=64 * 1024)
    flood = b"".join(frame(b"f" * 60_000, masked=False) for _ in range(5))
    rig.relay.send_after_upgrade = flood
    reader, writer, _ = await open_pty(rig.port)
    started = time.monotonic()
    got = 0
    while got < 5 * 60_000:
        got += len(await read_frame(reader))
    # 300 kB at 200 kB/s, less the burst: never faster than the rate allows.
    assert time.monotonic() - started >= (len(flood) - 1024) / rate - 0.1
    writer.close()


async def test_a_fifth_pty_socket_is_refused(rig: CoreRig) -> None:
    await rig.start()
    held = [await open_pty(rig.port) for _ in range(4)]
    assert rig.gateway.pty_sockets == 4
    response = await exchange(rig.port, upgrade())
    assert status(response) == 429
    assert len(rig.relay.heads) == 4
    held[0][1].close()
    await until(lambda: rig.gateway.pty_sockets == 3)
    _, writer, head = await open_pty(rig.port)
    assert head.startswith(b"HTTP/1.1 101 ")
    for _, w, _ in [*held, (None, writer, None)]:
        w.close()


@pytest.mark.parametrize(
    "request_bytes",
    [
        upgrade(key="short"),
        upgrade("Sec-WebSocket-Key: " + KEY),
        upgrade().replace(b"Upgrade: websocket", b"Upgrade: h2c"),
        upgrade().replace(b"Version: 13", b"Version: 8"),
    ],
    ids=["short-key", "two-keys", "not-websocket", "old-version"],
)
async def test_a_bad_upgrade_is_refused(rig: CoreRig, request_bytes: bytes) -> None:
    await rig.start()
    assert status(await exchange(rig.port, request_bytes)) == 400
    assert rig.relay.heads == []


async def refuse(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    await reader.readuntil(b"\r\n\r\n")
    writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
    await writer.drain()


async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    await reader.readuntil(b"\r\n\r\n")


async def stall(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    await reader.readuntil(b"\r\n\r\n")
    await asyncio.sleep(5)


async def huge_head(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    await reader.readuntil(b"\r\n\r\n")
    writer.write(b"HTTP/1.1 101 Switching Protocols\r\nX: " + b"a" * 8192)
    await writer.drain()
    await asyncio.sleep(5)


@pytest.mark.parametrize("handler", [refuse, hang_up, stall, huge_head])
async def test_a_relay_that_does_not_upgrade_is_a_502(
    rig: CoreRig, handler: Any
) -> None:
    await rig.start(head_timeout_s=0.5)
    rig.relay.handler = handler
    response = await exchange(rig.port, upgrade())
    assert status(response) == 502
    assert b"101" not in response


async def test_a_sandbox_that_hangs_up_mid_frame_ends_the_socket(
    rig: CoreRig,
) -> None:
    await rig.start()
    torn = frame(b"q" * 100, masked=False)[:20]

    async def tear(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 101 Switching Protocols\r\n\r\n" + torn)
        await writer.drain()

    rig.relay.handler = tear
    reader, writer, _ = await open_pty(rig.port)
    # The frame's header went on; its torn payload never does.
    assert await read_all(reader, 5) == torn[:2]
    writer.close()
    await until(lambda: rig.gateway.pty_sockets == 0)


async def test_cmd_relays_the_relays_whole_answer(rig: CoreRig) -> None:
    await rig.start()
    answer = b'{"exit_code":0,"stdout_tail":"","stderr_tail":""}'

    async def relay_cmd(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        rig.relay.seen.append(await read_request(reader))
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(answer)}\r\nConnection: close\r\n\r\n".encode()
            + answer
        )
        await writer.drain()

    rig.relay.handler = relay_cmd
    response = await exchange(rig.port, cmd(b'{"argv":[]}'))
    assert response.endswith(answer)


# --- /egress/cut: a narrowed network mode ends the open tunnels (C2b) --------------


async def _tunnels(
    rig: CoreRig, count: int
) -> tuple[Fake, list[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]:
    """`count` CONNECT tunnels held open through the gateway's :3128 to a fake egress
    that keeps each until the gateway closes it."""
    egress = Fake()

    async def hold(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        await reader.read()

    egress.handler = hold
    port = await egress.start()
    rig.gateway.config = dataclasses.replace(
        rig.gateway.config, egress_host="127.0.0.1", egress_port=port
    )
    conns = []
    for _ in range(count):
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", rig.gateway.ports[1]
        )
        writer.write(b"CONNECT github.com:443 HTTP/1.1\r\n\r\n")
        await writer.drain()
        await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        conns.append((reader, writer))
    await until(lambda: rig.gateway.proxy_conns == count)
    return egress, conns


async def test_a_cut_ends_every_open_tunnel_and_the_proxy_serves_on(
    rig: CoreRig,
) -> None:
    await rig.start()
    rig.gateway.cut_hold_s = 0.3
    egress, conns = await _tunnels(rig, 2)
    response = await exchange(rig.port, cut())
    assert status(response) == 200
    assert response.endswith(b'{"cut": 2}')
    for reader, writer in conns:
        assert await read_all(reader) == b""
        writer.close()
    await until(lambda: rig.gateway.proxy_conns == 0)
    # Nothing open: nothing to cut. While the hold runs (coder-egress's reload may not
    # be live yet) a new tunnel is refused before it reaches coder-egress; after it, it
    # works.
    assert (await exchange(rig.port, cut())).endswith(b'{"cut": 0}')
    held = await exchange(
        rig.gateway.ports[1], b"CONNECT github.com:443 HTTP/1.1\r\n\r\n"
    )
    assert status(held) == 503 and b"egress is being narrowed" in held
    await asyncio.sleep(0.35)
    _, more = await _tunnels(rig, 1)
    more[0][1].close()
    await egress.stop()


def test_the_hold_after_a_cut_outlasts_a_reload() -> None:
    assert gw.CUT_HOLD_S >= 5


async def test_a_cancel_that_is_not_a_cut_still_cancels(rig: CoreRig) -> None:
    await rig.start()
    egress, conns = await _tunnels(rig, 1)
    (task,) = rig.gateway._proxy_tasks
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert task.cancelled()
    assert rig.gateway.proxy_conns == 0
    conns[0][1].close()
    await egress.stop()
