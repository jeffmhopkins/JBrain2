"""The tunnel a paired phone reaches the box through from away (api/owner_tunnel.py,
docs/plans/OWNER_TUNNEL_PLAN.md §3.3): who gets a pipe, what goes through it, and when it is cut.

Security path. The app runs in a real uvicorn, since what matters here is sockets: the pump,
its backpressure and what each side sees when the other hangs up. The last test puts the repo's
own Caddyfile in a real Caddy at the far end and runs the phone's TLS through the pipe."""

import asyncio
import contextlib
import json
import socket
import ssl
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from jbrain.api import client_ip, owner_tunnel
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.owner_tunnel import enrollment, keys
from jbrain.owner_tunnel.guard import kick_device
from tests.unit.test_owner_devices import FakeOwnerDeviceRepo
from tests.unit.test_owner_site import (  # noqa: F401 - fixtures
    _client_cert,
    _owner_client,
    _Stack,
    key_dirs,
    stack,
)

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
_PUBLIC = {"X-JBrain-Ingress": "public", "X-Real-IP": "203.0.113.9"}


class _Upstream:
    """Stands in for the owner site: says back what it hears."""

    def __init__(self) -> None:
        self.conns: list[asyncio.StreamWriter] = []
        self.hung_up = asyncio.Event()

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.conns.append(writer)
        with contextlib.suppress(OSError):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        self.hung_up.set()
        writer.close()


class _Box:
    def __init__(self) -> None:
        self.app = create_app(Settings(database_url=_DB, vitals_sampler_enabled=False))
        self.phones = FakeOwnerDeviceRepo()
        self.app.state.owner_device_repo = self.phones
        self.app.state.ws_reauth_interval_s = 0.05
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        # No lifespan: the routes need the state above and nothing that a database backs.
        self.server = uvicorn.Server(
            uvicorn.Config(self.app, "127.0.0.1", self.port, lifespan="off", log_level="error")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def site(self, port: int) -> None:
        settings = self.app.state.settings
        settings.owner_site_host, settings.owner_site_port = "127.0.0.1", port

    def nonce(self) -> str:
        with httpx.Client(trust_env=False) as http:
            url = f"http://127.0.0.1:{self.port}/api/owner-tunnel/nonce"
            answer = http.get(url, headers=_PUBLIC)
        assert answer.headers["cache-control"] == "no-store"
        return answer.json()["nonce"]

    def dial(self, key: Any, site: dict[str, str] = _PUBLIC) -> connect:
        return self.knock({**site, **_hello(key, self.nonce())})

    def knock(self, headers: dict[str, str]) -> connect:
        url = f"ws://127.0.0.1:{self.port}/api/owner-tunnel"
        return connect(url, additional_headers=headers, proxy=None)


@pytest.fixture
def box() -> Iterator[_Box]:
    made = _Box()
    with client_ip.pinned(proxy=("127.0.0.1",)):
        made.thread.start()
        while not made.server.started:
            time.sleep(0.01)
        yield made
        made.server.should_exit = True
        made.thread.join(10)


@contextlib.asynccontextmanager
async def _upstream(box: _Box) -> AsyncIterator[_Upstream]:
    up = _Upstream()
    server = await asyncio.start_server(up.serve, "127.0.0.1", 0)
    box.site(server.sockets[0].getsockname()[1])
    try:
        yield up
    finally:
        server.close()


def _phone(box: _Box, **kw: Any) -> tuple[ec.EllipticCurvePrivateKey, str]:
    key = ec.generate_private_key(ec.SECP384R1())
    return key, box.phones.add(keys.public_key_sha256(key.public_key()), **kw)


def _hello(key: Any, nonce: str, label: bytes = owner_tunnel.HELLO_LABEL) -> dict[str, str]:
    message = label + enrollment.b64url_decode(nonce)
    der = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    if isinstance(key, ec.EllipticCurvePrivateKey):
        sig = key.sign(message, ec.ECDSA(hashes.SHA384()))
    else:
        sig = key.sign(message)
    return {
        owner_tunnel.NONCE_HEADER: nonce,
        owner_tunnel.KEY_HEADER: enrollment.b64url(der),
        owner_tunnel.SIG_HEADER: enrollment.b64url(sig),
    }


async def _refused(knock: connect) -> None:
    """Turned away in the upgrade itself: no socket opens, so nothing sent is ever buffered."""
    with pytest.raises(InvalidStatus) as caught:
        async with knock:
            pass
    assert caught.value.response.status_code == 403


async def _closed(ws: ClientConnection) -> int:
    with contextlib.suppress(ConnectionClosed):
        while True:
            await asyncio.wait_for(ws.recv(), 5)
    assert ws.close_code is not None
    return ws.close_code


def _run(go: Callable[[], Awaitable[None]]) -> None:
    async def bounded() -> None:
        await asyncio.wait_for(go(), 60)

    asyncio.run(bounded())


def test_a_confirmed_phone_gets_a_pipe_that_carries_large_uploads_whole(box: _Box) -> None:
    key, _ = _phone(box)
    sent = bytes(range(256)) * 4096 * 24  # 24 MB, past every buffer on the way

    async def go() -> None:
        async with _upstream(box) as up, box.dial(key) as ws:

            async def push() -> None:
                for i in range(0, len(sent), 32768):
                    await ws.send(sent[i : i + 32768])

            pushing = asyncio.ensure_future(push())
            got = bytearray()
            while len(got) < len(sent):
                got += await ws.recv()  # type: ignore[arg-type]
            await pushing
            assert bytes(got) == sent
            await ws.close()
            await asyncio.wait_for(up.hung_up.wait(), 5)

    _run(go)
    deadline = time.monotonic() + 5
    while box.app.state.owner_tunnels_open and time.monotonic() < deadline:
        time.sleep(0.01)
    assert box.app.state.owner_tunnels_open == {}


def test_the_site_hanging_up_closes_the_pipe(box: _Box) -> None:
    key, _ = _phone(box)

    async def go() -> None:
        async with _upstream(box) as up, box.dial(key) as ws:
            await ws.send(b"x")
            assert await ws.recv() == b"x"
            up.conns[0].close()
            assert await _closed(ws) == 1000

    _run(go)


@pytest.mark.parametrize("state", ["unknown", "pending", "revoked"])
def test_a_phone_the_owner_has_not_let_in_gets_no_pipe(box: _Box, state: str) -> None:
    key = ec.generate_private_key(ec.SECP384R1())
    if state != "unknown":
        key, _ = _phone(box, revoked=state == "revoked", confirmed=state != "pending")

    async def go() -> None:
        async with _upstream(box) as up:
            await _refused(box.dial(key))
            assert up.conns == []

    _run(go)


def test_a_hello_that_proves_nothing_gets_no_pipe(
    box: _Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, _ = _phone(box)
    other = ec.generate_private_key(ec.SECP384R1())
    n = box.nonce()
    tampered = bytearray(enrollment.b64url_decode(n))
    tampered[0] ^= 1
    hellos: list[dict[str, str]] = [
        {},
        # Someone else's public key, signed with their own.
        _hello(other, n) | {owner_tunnel.KEY_HEADER: _hello(key, n)[owner_tunnel.KEY_HEADER]},
        _hello(key, enrollment.b64url(bytes(56))),  # nonces this box never made
        _hello(key, enrollment.b64url(bytes(3))),
        _hello(key, enrollment.b64url(bytes(tampered))),
        _hello(key, n, label=b"another use\x00"),
        _hello(ec.generate_private_key(ec.SECP256R1()), n),
        _hello(ed25519.Ed25519PrivateKey.generate(), n),
        _hello(key, n) | {owner_tunnel.KEY_HEADER: "AAAA"},
        _hello(key, n) | {owner_tunnel.SIG_HEADER: "not base64!"},
    ]

    async def go() -> None:
        async with _upstream(box) as up:
            for hello in hellos:
                await _refused(box.knock(_PUBLIC | hello))
            assert up.conns == []
            assert box.phones.touched == []
            # Good once.
            async with box.knock(_PUBLIC | _hello(key, n)):
                pass
            await _refused(box.knock(_PUBLIC | _hello(key, n)))
            # And not for long.
            late = _hello(key, box.nonce())
            monkeypatch.setattr(owner_tunnel, "NONCE_S", -1.0)
            await _refused(box.knock(_PUBLIC | late))

    _run(go)


def test_one_nonce_sent_twice_at_once_opens_one_pipe() -> None:
    nonces = owner_tunnel.Nonces()
    n = nonces.make()
    assert nonces.good(n)
    assert nonces.spend(n)
    assert not nonces.spend(n)
    assert not owner_tunnel.Nonces().good(n)


@pytest.mark.parametrize("ingress", ["lan", "owner-tunnel", "preview", "nonsense"])
def test_only_the_public_site_has_a_tunnel(box: _Box, ingress: str) -> None:
    key, _ = _phone(box)
    site = {**_PUBLIC, "X-JBrain-Ingress": ingress}
    with httpx.Client(trust_env=False) as http:
        url = f"http://127.0.0.1:{box.port}/api/owner-tunnel/nonce"
        assert http.get(url, headers=site).status_code == 403
    _run(lambda: _refused(box.dial(key, site)))


def test_callers_are_limited_by_address(box: _Box) -> None:
    box.app.state.owner_tunnel_rate_limiter.capacity = 1
    key, _ = _phone(box)

    async def go() -> None:
        async with _upstream(box):
            async with box.dial(key):
                pass
            await _refused(box.dial(key))
            async with box.dial(key, {**_PUBLIC, "X-Real-IP": "203.0.113.10"}):
                pass

    _run(go)


def test_one_phone_holds_only_so_many(box: _Box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(owner_tunnel, "MAX_PER_DEVICE", 1)
    key, _ = _phone(box)
    other, _ = _phone(box)

    async def go() -> None:
        async with _upstream(box), box.dial(key):
            await _refused(box.dial(key))
            async with box.dial(other):
                pass

    _run(go)


def test_no_owner_site_is_said(box: _Box) -> None:
    key, _ = _phone(box)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        box.site(s.getsockname()[1])
    _run(lambda: _refused(box.dial(key)))
    assert box.app.state.owner_tunnels_open == {}


def test_removing_the_phone_cuts_its_pipes_at_once(box: _Box) -> None:
    box.app.state.ws_reauth_interval_s = 600
    key, device_id = _phone(box)

    async def go() -> None:
        async with _upstream(box) as up, box.dial(key) as ws:
            await ws.send(b"x")
            assert await ws.recv() == b"x"
            # A re-check that still finds it leaves the pipe alone.
            box.server.servers[0].get_loop().call_soon_threadsafe(kick_device, box.app, device_id)
            await ws.send(b"y")
            assert await ws.recv() == b"y"
            await box.phones.revoke(None, device_id)  # type: ignore[arg-type]
            box.server.servers[0].get_loop().call_soon_threadsafe(kick_device, box.app, device_id)
            assert await _closed(ws) == owner_tunnel.REFUSED
            await asyncio.wait_for(up.hung_up.wait(), 5)

    _run(go)


def test_a_check_that_fails_is_tried_again_but_not_forever(
    box: _Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, _ = _phone(box)
    fails = 0
    real = box.phones.touch_active

    async def flaky(key_hash: str, ingress: str) -> Any:
        nonlocal fails
        if fails:
            fails -= 1
            raise OSError("no database")
        return await real(key_hash, ingress)

    monkeypatch.setattr(box.phones, "touch_active", flaky)

    async def go() -> None:
        nonlocal fails
        async with _upstream(box), box.dial(key) as ws:
            fails = 2
            await asyncio.sleep(0.4)
            await ws.send(b"x")
            assert await ws.recv() == b"x"
            fails = 1000
            assert await _closed(ws) == owner_tunnel.REFUSED

    _run(go)


def test_a_phones_tls_ends_at_the_real_owner_site(
    box: _Box,
    stack: _Stack,  # noqa: F811
    tmp_path: Path,
) -> None:
    stack.start()
    box.site(stack.ports["owner"])
    cert, key_pem, key_hash = _client_cert(
        stack.files.read("enroll-ca.key") or b"", stack.files.read("enroll-ca.crt") or b""
    )
    key = serialization.load_pem_private_key(key_pem, None)
    box.phones.add(key_hash)
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = _owner_client(stack, tmp_path, (cert, key_pem)).wrap_bio(
        incoming, outgoing, server_hostname=keys.OWNER_HOST
    )

    async def go() -> None:
        async with box.dial(key) as ws:

            async def drive(step: Callable[[], Any]) -> Any:
                while True:
                    try:
                        return step()
                    except ssl.SSLWantReadError:
                        if waiting := outgoing.read():
                            await ws.send(waiting)
                        incoming.write(await ws.recv())  # type: ignore[arg-type]

            await drive(tls.do_handshake)
            tls.write(
                f"GET /api/echo HTTP/1.1\r\nHost: {keys.OWNER_HOST}\r\n"
                "X-JBrain-Device: forged\r\nX-Real-IP: 192.168.1.50\r\n\r\n".encode()
            )
            await ws.send(outgoing.read())
            seen = b""
            while b"}" not in seen:
                seen += await drive(lambda: tls.read(65536))
            told = json.loads(seen.partition(b"\r\n\r\n")[2])
            assert told["x-jbrain-ingress"] == "owner-tunnel"
            assert told["x-jbrain-device"] == key_hash
            # The gateway's own address, never one the phone chose.
            assert told["x-real-ip"] == "127.0.0.1"

    _run(go)


def test_the_app_signs_what_the_box_checks() -> None:
    # Two languages, one handshake: each side's own tests would pass with the label changed.
    android = Path(__file__).resolve().parents[3] / "android"
    app = android / "app/src/main/java/com/jbrain/app"
    # The tunnel is the phone app's and the watch app's, shared (W2 of WATCH_APP_PLAN.md).
    tunnel = (android / "boxlink/src/main/java/com/jbrain/boxlink/Tunnel.kt").read_text()
    label = owner_tunnel.HELLO_LABEL.decode().replace("\0", "\\u0000")
    assert f'LABEL = "{label}"' in tunnel
    assert 'PATH = "/api/owner-tunnel"' in tunnel
    for header in (owner_tunnel.KEY_HEADER, owner_tunnel.NONCE_HEADER, owner_tunnel.SIG_HEADER):
        assert header in tunnel
    assert "public_url" in (app / "StartPage.kt").read_text()
