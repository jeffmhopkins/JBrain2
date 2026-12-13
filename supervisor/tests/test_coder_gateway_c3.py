"""The gateway's C3 surface (CODER_SESSIONS_PLAN §3 step 5, §5 C3): holds on `/llm`,
the `/relay` WebSocket with its own frame cap and per-session byte and frame budget,
and the `/preview/<port>` route with the owner's browser headers stripped. A security
path at 100%, over real loopback sockets against a fake api and a fake relay.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from tests.test_coder_gateway import (
    OK,
    Rig,
    closed_port,
    gw,
    read_request,
    send,
    status,
)
from tests.test_coder_gateway_core import (
    RELAY,
    CoreRig,
    exchange,
    frame,
    read_frame,
    upgrade,
)

COMPLETION = (
    b"POST /llm/v1/chat/completions HTTP/1.1\r\nHost: gw\r\nContent-Length: 2\r\n\r\n{}"
)
HOLDS: dict[str, Any] = {
    "hold_retry_s": 0.01,
    "hold_backstop_s": 5.0,
    "plain_hold_s": 5.0,
}


def unavailable(hold: str | None) -> bytes:
    marker = f"X-Coder-Hold: {hold}\r\n" if hold is not None else ""
    return (
        f"HTTP/1.1 503 Service Unavailable\r\n{marker}Content-Length: 4\r\n"
        "Connection: close\r\n\r\nheld"
    ).encode()


@pytest.fixture
async def rig() -> Any:
    made = Rig()
    yield made
    if made.gateway is not None:
        await made.gateway.close()
    await made.api.stop()
    await made.egress.stop()


@pytest.fixture
async def core() -> Any:
    made = CoreRig()
    yield made
    if made.gateway is not None:
        await made.gateway.close()
    await made.relay.stop()


# --- holds ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("head", "reason"),
    [
        (b"HTTP/1.1 200 OK\r\nX-Coder-Hold: busy\r\n\r\n", None),
        (b"HTTP/1.1 503 X\r\nX-Coder-Hold: update\r\n\r\n", "update"),
        (b"HTTP/1.1 503 X\r\nx-coder-hold:  Reattach \r\n\r\n", "reattach"),
        (b"HTTP/1.1 503 X\r\nX-Coder-Hold: busy\r\n\r\n", "busy"),
        (b"HTTP/1.1 503 X\r\nX-Coder-Hold: forever\r\n\r\n", ""),
        (b"HTTP/1.1 503 X\r\nContent-Length: 0\r\n\r\n", ""),
        (b"garbage\r\n\r\n", None),
    ],
)
def test_hold_reason(head: bytes, reason: str | None) -> None:
    assert gw.hold_reason(head) == reason


def scripted(answers: list[bytes]) -> Any:
    """An api handler answering each connection with the next scripted response."""

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        await read_request(reader)
        writer.write(answers.pop(0) if len(answers) > 1 else answers[0])
        await writer.drain()

    return handler


@pytest.mark.parametrize("reason", ["update", "reattach", "busy", None])
async def test_a_transient_refusal_is_held_then_served(
    rig: Rig, reason: str | None
) -> None:
    await rig.start(**HOLDS)
    rig.api.handler = scripted([unavailable(reason), unavailable(reason), OK])
    response = await send(rig.http_port, COMPLETION)
    assert status(response) == 200 and response.endswith(b"ok")
    assert rig.gateway.holds == 2


async def test_a_marked_hold_ends_at_its_backstop(rig: Rig) -> None:
    await rig.start(**{**HOLDS, "hold_backstop_s": 0.05})
    rig.api.handler = scripted([unavailable("busy")])
    started = time.monotonic()
    response = await send(rig.http_port, COMPLETION)
    assert status(response) == 503 and response.endswith(b"held")
    assert time.monotonic() - started >= 0.05 and rig.gateway.holds >= 2


async def test_an_unmarked_503_is_held_for_less_long(rig: Rig) -> None:
    await rig.start(**{**HOLDS, "plain_hold_s": 0.05})
    rig.api.handler = scripted([unavailable(None)])
    response = await send(rig.http_port, COMPLETION)
    assert status(response) == 503 and rig.gateway.holds >= 2


async def test_an_unreachable_api_is_held_then_502(rig: Rig) -> None:
    await rig.start(api_port=closed_port(), **{**HOLDS, "hold_backstop_s": 0.05})
    response = await send(rig.http_port, COMPLETION)
    assert status(response) == 502 and rig.gateway.holds >= 2


async def test_mcp_is_never_held(rig: Rig) -> None:
    await rig.start(**HOLDS)
    rig.api.handler = scripted([unavailable("busy")])
    response = await send(rig.http_port, b"GET /mcp HTTP/1.1\r\n\r\n")
    assert status(response) == 503 and rig.gateway.holds == 0


async def test_an_api_that_closes_without_a_head_is_a_502(rig: Rig) -> None:
    await rig.start(**HOLDS)

    async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        await read_request(reader)
        writer.write(b"HTTP/1.1 200")

    rig.api.handler = hang_up
    assert status(await send(rig.http_port, COMPLETION)) == 502


async def test_a_held_request_ends_when_the_sandbox_leaves(rig: Rig) -> None:
    await rig.start(**{**HOLDS, "hold_retry_s": 0.05})
    rig.api.handler = scripted([unavailable("busy")])
    _, writer = await asyncio.open_connection("127.0.0.1", rig.http_port)
    writer.write(COMPLETION)
    await writer.drain()
    deadline = time.monotonic() + 5
    while rig.gateway.holds == 0:
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)
    writer.close()
    deadline = time.monotonic() + 5
    while rig.gateway.lanes["llm"].count:
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)


# --- /relay ----------------------------------------------------------------------


def relay_upgrade(secret: str | None = RELAY) -> bytes:
    return upgrade(secret=secret).replace(b"GET /pty ", b"GET /relay ")


async def open_relay(
    port: int,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(relay_upgrade())
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    return reader, writer, head


async def test_relay_upgrades_and_carries_frames_past_the_pty_cap(
    core: CoreRig,
) -> None:
    await core.start(pty_frame=1024, relay_frame=8192)
    reader, writer, head = await open_relay(core.port)
    assert head.startswith(b"HTTP/1.1 101 ")
    upstream = core.relay.heads[0].lower()
    assert upstream.startswith(b"get /relay http/1.1\r\n")
    assert RELAY.lower().encode() not in upstream and b"cookie" not in upstream
    big = b"j" * 4000
    writer.write(frame(big))
    await writer.drain()
    assert await read_frame(reader) == big
    writer.close()


async def test_relay_frames_over_its_cap_end_the_socket(core: CoreRig) -> None:
    await core.start(relay_frame=1024)
    reader, writer, _ = await open_relay(core.port)
    writer.write(frame(b"a" * 1025))
    await writer.drain()
    assert await asyncio.wait_for(reader.read(), 5) == b""
    assert core.relay.frames == []


async def test_a_third_relay_socket_is_refused(core: CoreRig) -> None:
    await core.start()
    held = [await open_relay(core.port) for _ in range(2)]
    assert core.gateway.relay_sockets == 2
    assert status(await exchange(core.port, relay_upgrade())) == 429
    for _, w, _ in held:
        w.close()


async def test_relay_frames_are_held_to_the_sessions_frame_rate(
    core: CoreRig,
) -> None:
    await core.start(relay_frame_rate=50, relay_frame_burst=1)
    reader, writer, _ = await open_relay(core.port)
    started = time.monotonic()
    for i in range(6):
        writer.write(frame(b"%d" % i))
    await writer.drain()
    for i in range(6):
        assert await read_frame(reader) == b"%d" % i
    # Five frames past a burst of one at 50/s, inbound: at least 0.1 s.
    assert time.monotonic() - started >= 0.09
    writer.close()


async def test_relay_needs_the_secret(core: CoreRig) -> None:
    await core.start()
    assert status(await exchange(core.port, relay_upgrade(secret=None))) == 401
    assert core.relay.heads == []


# --- /preview --------------------------------------------------------------------


def preview(method: str, target: str, *extra: str, body: bytes = b"") -> bytes:
    lines = [f"{method} {target} HTTP/1.1", "Host: abc-coder.preview.example"]
    lines += [*extra, f"X-Coder-Relay: {RELAY}"]
    if body:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


async def test_preview_reaches_the_relay_with_browser_headers_stripped(
    core: CoreRig,
) -> None:
    await core.start()
    core.relay.handler = core.relay.answer_ok
    response = await exchange(
        core.port,
        preview(
            "GET",
            "/preview/5173/src/main.ts?import&t=1",
            "Accept: text/javascript",
            "Cookie: session=owner",
            "Authorization: Bearer owner",
            "Referer: https://owner.example/chat",
            "X-Real-IP: 1.2.3.4",
            "X-Forwarded-For: 1.2.3.4",
            "Cf-Ray: abc",
            "X-JBrain-Owner: 1",
        ),
    )
    assert status(response) == 200 and response.endswith(b"ok")
    head, _ = core.relay.seen[0]
    assert head.startswith(b"GET /preview/5173/src/main.ts?import&t=1 HTTP/1.1\r\n")
    lowered = head.lower()
    assert b"accept: text/javascript" in lowered
    for banned in (
        b"cookie",
        b"authorization",
        b"referer",
        b"x-real-ip",
        b"x-forwarded",
        b"cf-ray",
        b"x-jbrain",
        b"x-coder-relay",
        b"abc-coder",
    ):
        assert banned not in lowered


async def test_preview_post_carries_its_body(core: CoreRig) -> None:
    await core.start()
    core.relay.handler = core.relay.answer_ok
    response = await exchange(
        core.port, preview("POST", "/preview/5180/form", body=b"a=1")
    )
    assert status(response) == 200
    assert core.relay.seen[0][1] == b"a=1"


@pytest.mark.parametrize(
    ("request_bytes", "code"),
    [
        (preview("POST", "/preview/5173/", body=b"x" * 33), 413),
        (preview("HEAD", "/preview/5173/", "Content-Length: 3"), 400),
        (preview("GET", "/preview/5173/../pty"), 400),
        (preview("PUT", "/preview/5173/"), 405),
    ],
)
async def test_preview_refusals(core: CoreRig, request_bytes: bytes, code: int) -> None:
    await core.start(preview_body=32)
    assert status(await exchange(core.port, request_bytes)) == code
    assert core.relay.seen == []


async def test_preview_relay_unreachable_is_a_502(core: CoreRig) -> None:
    await core.start(relay_port=closed_port())
    assert status(await exchange(core.port, preview("GET", "/preview/5173/"))) == 502


async def test_a_preview_the_relay_never_answers_is_a_502(core: CoreRig) -> None:
    await core.start()

    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        await read_request(reader)

    core.relay.handler = silent
    assert status(await exchange(core.port, preview("GET", "/preview/5173/"))) == 502


# --- /vnc ------------------------------------------------------------------------


def vnc_upgrade(secret: str | None = RELAY) -> bytes:
    return upgrade(secret=secret).replace(b"GET /pty ", b"GET /vnc ")


async def open_vnc(
    port: int,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(vnc_upgrade())
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    return reader, writer, head


async def test_vnc_is_not_found_without_the_desktop(core: CoreRig) -> None:
    await core.start()
    assert status(await exchange(core.port, vnc_upgrade())) == 404
    assert core.relay.heads == []


async def test_vnc_needs_the_secret(core: CoreRig) -> None:
    await core.start(desktop=True)
    assert status(await exchange(core.port, vnc_upgrade(secret=None))) == 401
    assert core.relay.heads == []


async def test_vnc_upgrades_and_carries_frames(core: CoreRig) -> None:
    await core.start(desktop=True)
    reader, writer, head = await open_vnc(core.port)
    assert head.startswith(b"HTTP/1.1 101 ")
    upstream = core.relay.heads[0].lower()
    assert upstream.startswith(b"get /vnc http/1.1\r\n")
    assert RELAY.lower().encode() not in upstream and b"cookie" not in upstream
    writer.write(frame(b"RFB"))
    await writer.drain()
    assert await read_frame(reader) == b"RFB"
    writer.close()


async def test_vnc_frames_over_their_cap_end_the_socket(core: CoreRig) -> None:
    await core.start(desktop=True, vnc_frame=1024)
    reader, writer, _ = await open_vnc(core.port)
    writer.write(frame(b"a" * 1025))
    await writer.drain()
    assert await asyncio.wait_for(reader.read(), 5) == b""
    assert core.relay.frames == []


async def test_a_third_vnc_socket_is_refused(core: CoreRig) -> None:
    await core.start(desktop=True)
    held = [await open_vnc(core.port) for _ in range(2)]
    assert core.gateway.vnc_sockets == 2
    assert status(await exchange(core.port, vnc_upgrade())) == 429
    for _, w, _ in held:
        w.close()
    deadline = time.monotonic() + 5
    while core.gateway.vnc_sockets:
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)


async def test_vnc_input_is_held_to_its_own_byte_rate(core: CoreRig) -> None:
    await core.start(desktop=True, vnc_rate_in=10_000, vnc_burst_in=1000)
    reader, writer, _ = await open_vnc(core.port)
    started = time.monotonic()
    for _ in range(3):
        writer.write(frame(b"k" * 994))
    await writer.drain()
    for _ in range(3):
        assert await read_frame(reader) == b"k" * 994
    # Two kilobytes past a 1 kB burst at 10 kB/s, inbound: at least 0.2 s.
    assert time.monotonic() - started >= 0.19
    writer.close()
