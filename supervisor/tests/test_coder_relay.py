"""The sandbox-side coder-relay (deploy/coder/relay/coder_relay.py; CODER_SESSIONS_PLAN
§3 step 6, §5 C2).

The relay is loaded by path, as the image runs it, and driven over real loopback sockets
with real child processes and a real pty. What is pinned: `/cmd` runs the create-time
clone and nothing else (the argv shape, the URL and branch rules, the clone's
environment), one command at a time with a bounded output tail and a kill on timeout;
`/pty` speaks RFC 6455 with a 1 MiB message cap and refuses unmasked or malformed
frames.
"""

from __future__ import annotations

import asyncio
import base64
import fcntl
import importlib.util
import json
import os
import struct
import sys
import termios
import time
from pathlib import Path
from types import SimpleNamespace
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
    spec = importlib.util.spec_from_file_location("coder_relay", RELAY_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["coder_relay"] = module
    spec.loader.exec_module(module)
    return module


relay = _load()

URL = "https://github.com/owner/repo.git"
KEY = base64.b64encode(b"k" * 16).decode()


def clone_argv(work: str, branch: str = "main", url: str = URL) -> list[str]:
    return ["git", "clone", "--depth", "50", "--branch", branch, url, work]


def script(path: Path, body: str) -> str:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


def make_config(tmp_path: Path, **overrides: Any) -> Any:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    base: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": 0,
        "home": str(home),
        "work_dir": str(home / "work"),
        "git": script(tmp_path / "git", 'echo "$@"\necho oops >&2\nexit 3\n'),
        "shell": ("cat",),
        "apt_restore": str(tmp_path / "no-apt-restore"),
    }
    base.update(overrides)
    return relay.Config(**base)


@pytest.fixture
async def server(tmp_path: Path) -> AsyncIterator[Any]:
    r = relay.Relay(make_config(tmp_path))
    await r.start()
    yield r
    await r.close()


async def raw_request(port: int, data: bytes) -> tuple[int, dict[str, Any]]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    await writer.drain()
    resp = await reader.read()
    writer.close()
    head, _, body = resp.partition(b"\r\n\r\n")
    status = int(head.split(b" ")[1])
    return status, json.loads(body) if body else {}


async def post_cmd(port: int, body: Any) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode()
    return await raw_request(
        port,
        b"POST /cmd HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(data) + data,
    )


# --- argv validation (the security path) -------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/o/r",
        "https://git.example.org:8443/o/r.git",
    ],
)
def test_valid_urls(url: str) -> None:
    assert relay.valid_https_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/o/r",
        "ssh://github.com/o/r",
        "file:///etc",
        "https://user:pw@github.com/o/r",
        "https://tok@github.com/o/r",
        "https://github.com/o/r?x=1",
        "https://github.com/o/r#frag",
        "https:///o/r",
        "https://github.com:99999/o/r",
        "https://github.com:0/o/r",
        "https://github.com/o r",
        "https://[::1/o/r",
        "",
        "https://github.com/" + "a" * 2100,
    ],
)
def test_invalid_urls(url: str) -> None:
    assert not relay.valid_https_url(url)


def test_validate_accepts_the_init_of_an_empty_work_dir(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    argv, cwd, timeout = relay.validate_cmd(
        {"argv": ["git", "init", "-q", "-b", "main", config.work_dir]}, config
    )
    assert argv == [config.git, "init", "-q", "-b", "main", config.work_dir]
    assert (cwd, timeout) == (config.home, 900)


def test_validate_accepts_exactly_the_clone(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    argv, cwd, timeout = relay.validate_cmd(
        {"argv": clone_argv(config.work_dir, "feature/x-1.2")}, config
    )
    assert argv == [config.git, *clone_argv(config.work_dir, "feature/x-1.2")[1:]]
    assert (cwd, timeout) == (config.home, 900)
    _, cwd, timeout = relay.validate_cmd(
        {"argv": clone_argv(config.work_dir), "cwd": config.work_dir, "timeout_s": 5},
        config,
    )
    assert (cwd, timeout) == (config.work_dir, 5)


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ([], "body must be an object"),
        ({"argv": [], "env": {}}, "unknown field env"),
        ({"argv": "git clone"}, "argv must be a list of strings"),
        ({"argv": ["git", 1]}, "argv must be a list of strings"),
        ({"argv": ["sh", "-c", "id"]}, "argv is not the clone or init command"),
        ({"argv": [*clone_argv("W"), "x"]}, "argv is not the clone or init command"),
        (
            {"argv": ["git", "clone", "--depth", "1", "--branch", "m", URL, "W"]},
            "argv is not the clone or init command",
        ),
        (
            {"argv": ["git", "init", "-b", "main", "W"]},
            "argv is not the clone or init command",
        ),
        (
            {"argv": ["git", "init", "-q", "-b", "main", "W", "x"]},
            "argv is not the clone or init command",
        ),
        ({"argv": ["git", "init", "-q", "-b", "--template=/x", "W"]}, "bad branch"),
        ({"argv": ["git", "init", "-q", "-b", "main", "/etc"]}, "bad destination"),
        ({"argv": clone_argv("W", "--upload-pack=x")}, "bad branch"),
        ({"argv": clone_argv("W", "-b")}, "bad branch"),
        ({"argv": clone_argv("W", "a b")}, "bad branch"),
        ({"argv": clone_argv("W", "")}, "bad branch"),
        ({"argv": clone_argv("W", "a" * 201)}, "bad branch"),
        ({"argv": clone_argv("W", url="ext::sh -c id")}, "bad repo url"),
        ({"argv": clone_argv("/etc")}, "bad destination"),
        ({"argv": clone_argv("W"), "cwd": "/"}, "bad cwd"),
        ({"argv": clone_argv("W"), "timeout_s": 901}, "bad timeout_s"),
        ({"argv": clone_argv("W"), "timeout_s": 0}, "bad timeout_s"),
        ({"argv": clone_argv("W"), "timeout_s": True}, "bad timeout_s"),
        ({"argv": clone_argv("W"), "timeout_s": 1.5}, "bad timeout_s"),
    ],
)
def test_validate_refuses(body: Any, detail: str) -> None:
    config = relay.Config(work_dir="W")
    with pytest.raises(relay.HttpError) as info:
        relay.validate_cmd(body, config)
    assert (info.value.status, info.value.detail) == (400, detail)


def test_clone_env_is_pinned() -> None:
    env = relay.clone_env(
        relay.Config(), {"PATH": "/bin", "GIT_SSH_COMMAND": "x", "GIT_DIR": "/"}
    )
    assert env == {
        "PATH": "/bin",
        "HOME": "/home/coder",
        "HTTPS_PROXY": "http://gw:3128",
        "https_proxy": "http://gw:3128",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "https",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }


# --- HTTP surface --------------------------------------------------------------------


async def test_health(server: Any) -> None:
    assert await raw_request(server.port, b"GET /health HTTP/1.1\r\n\r\n") == (
        200,
        {"ok": True},
    )


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (b"GET /nope HTTP/1.1\r\n\r\n", 404),
        (b"GET /health?x HTTP/1.1\r\n\r\n", 404),
        (b"POST /health HTTP/1.1\r\n\r\n", 405),
        (b"GET /cmd HTTP/1.1\r\n\r\n", 405),
        (b"GET /\xff HTTP/1.1\r\n\r\n", 400),
        (b"GET /health\r\n\r\n", 400),
        (b"GET /health FTP/1.0\r\n\r\n", 400),
        (b"GET /health HTTP/1.1\r\nno-colon\r\n\r\n", 400),
        (b"GET /health HTTP/1.1\r\n x: y\r\n\r\n", 400),
        (b"POST /cmd HTTP/1.1\r\n\r\n", 400),
        (b"POST /cmd HTTP/1.1\r\nContent-Length: -1\r\n\r\n", 400),
        (
            b"POST /cmd HTTP/1.1\r\nContent-Length: 1\r\nTransfer-Encoding: chunked"
            b"\r\n\r\nx",
            400,
        ),
        (b"POST /cmd HTTP/1.1\r\nContent-Length: 99999\r\n\r\n", 413),
        (b"POST /cmd HTTP/1.1\r\nContent-Length: 3\r\n\r\n{x}", 400),
        (b"POST /cmd HTTP/1.1\r\nContent-Length: 2\r\n\r\n[]", 400),
    ],
)
async def test_http_refusals(server: Any, data: bytes, status: int) -> None:
    assert (await raw_request(server.port, data))[0] == status


async def test_connection_edge_cases(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # EOF before a head, a head over the limit, a body cut short: closed, no answer.
    for data in (b"GET /hea", b"x" * (relay.HEAD_LIMIT + 10)):
        reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
        writer.write(data)
        writer.write_eof()
        assert await reader.read() == b""
        writer.close()
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    writer.write(b"POST /cmd HTTP/1.1\r\nContent-Length: 10\r\n\r\n{}")
    writer.write_eof()
    assert await reader.read() == b""
    writer.close()
    monkeypatch.setattr(relay, "HEAD_TIMEOUT_S", 0.05)
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    assert await reader.read() == b""
    writer.close()


# --- /cmd ----------------------------------------------------------------------------


async def test_cmd_runs_the_clone_with_the_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_SSH_COMMAND", "evil")
    git = script(
        tmp_path / "fake-git",
        'echo "$@"\necho "$https_proxy|$HTTPS_PROXY|$GIT_ALLOW_PROTOCOL|'
        '$GIT_CONFIG_GLOBAL|$GIT_SSH_COMMAND|$HOME|$(pwd)"\necho oops >&2\nexit 3\n',
    )
    config = make_config(tmp_path, git=git)
    r = relay.Relay(config)
    await r.start()
    try:
        status, body = await post_cmd(r.port, {"argv": clone_argv(config.work_dir)})
    finally:
        await r.close()
    assert status == 200
    assert body == {
        "exit_code": 3,
        "stdout_tail": f"clone --depth 50 --branch main {URL} {config.work_dir}\n"
        f"http://gw:3128|http://gw:3128|https|/dev/null||{config.home}|{config.home}\n",
        "stderr_tail": "oops\n",
        "timed_out": False,
    }


async def test_cmd_tail_is_bounded(tmp_path: Path) -> None:
    git = script(
        tmp_path / "loud-git",
        "head -c 100000 /dev/zero | tr '\\0' a\nprintf END\n",
    )
    config = make_config(tmp_path, git=git)
    result = await relay.run_cmd([git], config.home, 10, config)
    assert result["exit_code"] == 0
    assert len(result["stdout_tail"]) == relay.TAIL_BYTES
    assert result["stdout_tail"].endswith("aEND")


async def test_cmd_timeout_kills_the_group(tmp_path: Path) -> None:
    git = script(tmp_path / "slow-git", "sleep 30 &\nwait\n")
    config = make_config(tmp_path, git=git)
    result = await relay.run_cmd([git], config.home, 1, config)
    assert result["timed_out"] is True
    assert result["exit_code"] == -9


async def test_cmd_one_at_a_time(tmp_path: Path) -> None:
    git = script(tmp_path / "slow-git", "sleep 0.5\n")
    config = make_config(tmp_path, git=git)
    r = relay.Relay(config)
    await r.start()
    try:
        body = {"argv": clone_argv(config.work_dir)}
        first = asyncio.create_task(post_cmd(r.port, body))
        await asyncio.sleep(0.2)
        assert await post_cmd(r.port, body) == (
            409,
            {"detail": "a command is already running"},
        )
        assert (await first)[0] == 200
        assert (await post_cmd(r.port, body))[0] == 200
    finally:
        await r.close()


async def test_cmd_start_failure(tmp_path: Path) -> None:
    config = make_config(tmp_path, git=str(tmp_path / "missing"))
    r = relay.Relay(config)
    await r.start()
    try:
        status, body = await post_cmd(r.port, {"argv": clone_argv(config.work_dir)})
        assert (status, body) == (500, {"detail": "command failed to start"})
        assert not r.cmd_busy
    finally:
        await r.close()


# --- /upload -------------------------------------------------------------------------


def _name(name: str) -> str:
    return base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")


async def post_upload(
    port: int, data: bytes, name: str | None, extra: bytes = b""
) -> tuple[int, dict[str, Any]]:
    head = b"POST /upload HTTP/1.1\r\nContent-Length: %d\r\n" % len(data)
    if name is not None:
        head += b"X-Upload-Name: " + _name(name).encode() + b"\r\n"
    return await raw_request(port, head + extra + b"\r\n" + data)


async def test_upload_writes_a_new_file_each_time(server: Any) -> None:
    home = Path(server.config.home)
    status, body = await post_upload(server.port, b"one", "notes.txt")
    assert (status, body) == (
        200,
        {"path": str(home / "uploads" / "notes.txt"), "bytes": 3},
    )
    status, body = await post_upload(server.port, b"two", "notes.txt")
    assert body["path"] == str(home / "uploads" / "notes (2).txt")
    status, body = await post_upload(server.port, b"", "Makefile")
    assert body["path"] == str(home / "uploads" / "Makefile")
    status, body = await post_upload(server.port, b"x", "Makefile")
    assert body["path"] == str(home / "uploads" / "Makefile (2)")
    assert (home / "uploads" / "notes.txt").read_bytes() == b"one"
    assert (home / "uploads" / "notes (2).txt").read_bytes() == b"two"


async def test_upload_never_writes_through_a_link(server: Any, tmp_path: Path) -> None:
    uploads = Path(server.config.home) / "uploads"
    uploads.mkdir()
    target = tmp_path / "outside"
    (uploads / "a.txt").symlink_to(target)
    _, body = await post_upload(server.port, b"x", "a.txt")
    assert body["path"] == str(uploads / "a (2).txt")
    assert not target.exists()


@pytest.mark.parametrize(
    ("given", "named"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\shot.png", "shot.png"),
        (".bashrc", "bashrc"),
        ("-rf", "rf"),
        ("ünïcode name;$(x).py", "_n_code name__(x).py"),
        ("...", "attachment"),
        ("", "attachment"),
        ("a" * 200 + ".tar.gz", "a" * 117 + ".gz"),
        ("b" * 200 + ".thisextensionistoolong", "b" * 120),
    ],
)
def test_upload_names_stay_plain_and_inside(given: str, named: str) -> None:
    assert relay.upload_name(_name(given)) == named


def test_upload_name_that_is_not_base64() -> None:
    assert relay.upload_name("%%%") == "attachment"
    assert (
        relay.upload_name(base64.urlsafe_b64encode(b"\xff\xfe").decode())
        == "attachment"
    )


async def test_upload_refusals(server: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await raw_request(server.port, b"POST /upload HTTP/1.1\r\n\r\n"))[0] == 400
    chunked = (
        b"POST /upload HTTP/1.1\r\nTransfer-Encoding: chunked\r\n"
        b"Content-Length: 1\r\n\r\nx"
    )
    assert (await raw_request(server.port, chunked))[0] == 400
    monkeypatch.setattr(relay, "UPLOAD_LIMIT", 2)
    assert (await post_upload(server.port, b"abc", "x"))[0] == 413
    assert (await raw_request(server.port, b"GET /upload HTTP/1.1\r\n\r\n"))[0] == 405


async def test_upload_without_a_name_and_a_full_disk(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, body = await post_upload(server.port, b"x", None)
    assert body["path"].endswith("/uploads/attachment")

    def full(*_a: Any, **_k: Any) -> Any:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(relay, "write_new", full)
    assert await post_upload(server.port, b"x", "y") == (
        507,
        {"detail": "could not write the file: No space left on device"},
    )


def test_write_new_gives_up_after_many(tmp_path: Path) -> None:
    for n in range(1, 1000):
        (tmp_path / ("f" if n == 1 else f"f ({n})")).write_bytes(b"")
    with pytest.raises(OSError, match="too many files"):
        relay.write_new(str(tmp_path), "f", b"x")


# --- WebSocket framing ---------------------------------------------------------------


def masked(opcode: int, payload: bytes, *, fin: bool = True, rsv: int = 0) -> bytes:
    mask = b"\x01\x02\x03\x04"
    n = len(payload)
    b0 = (0x80 if fin else 0) | rsv | opcode
    if n < 126:
        head = struct.pack("!BB", b0, 0x80 | n)
    elif n < 1 << 16:
        head = struct.pack("!BBH", b0, 0x80 | 126, n)
    else:
        head = struct.pack("!BBQ", b0, 0x80 | 127, n)
    body = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return head + mask + body


def test_ws_frame_lengths() -> None:
    assert relay.ws_frame(2, b"ab") == b"\x82\x02ab"
    assert relay.ws_frame(2, b"a" * 200)[:4] == b"\x82\x7e\x00\xc8"
    assert relay.ws_frame(2, b"a" * 70000)[:10] == b"\x82\x7f" + struct.pack(
        "!Q", 70000
    )
    assert relay.ws_accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    b0, b1 = await reader.readexactly(2)
    n = b1 & 0x7F
    if n == 126:
        (n,) = struct.unpack("!H", await reader.readexactly(2))
    elif n == 127:
        (n,) = struct.unpack("!Q", await reader.readexactly(8))
    return b0 & 0x0F, await reader.readexactly(n)


async def open_pty(
    port: int, *, extra: bytes = b""
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        b"GET /pty HTTP/1.1\r\nUpgrade: websocket\r\n"
        b"Connection: keep-alive, Upgrade\r\n"
        b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
        + KEY.encode()
        + b"\r\n"
        + extra
        + b"\r\n"
    )
    head = await reader.readuntil(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 101 ")
    assert relay.ws_accept(KEY).encode() in head
    return reader, writer


async def read_until(reader: asyncio.StreamReader, needle: bytes) -> bytes:
    seen = b""
    while needle not in seen:
        opcode, data = await asyncio.wait_for(read_frame(reader), 5)
        if opcode == 2:
            seen += data
    return seen


async def read_close(reader: asyncio.StreamReader) -> int:
    while True:
        opcode, data = await asyncio.wait_for(read_frame(reader), 5)
        if opcode == 8:
            return struct.unpack("!H", data)[0]


async def test_pty_echo_ping_resize_and_close(server: Any) -> None:
    reader, writer = await open_pty(server.port)
    writer.write(masked(2, b"hello\n"))
    assert b"hello" in await read_until(reader, b"hello")
    writer.write(masked(9, b"pp"))
    writer.write(masked(10, b"ignored"))
    # The tty echo and cat's copy can arrive as separate frames ahead of the pong.
    while (frame := await asyncio.wait_for(read_frame(reader), 5))[0] != 10:
        assert frame[0] == 2
    assert frame == (10, b"pp")
    # Fragmented binary message, a ping between fragments.
    writer.write(masked(2, b"frag", fin=False))
    writer.write(masked(9, b""))
    writer.write(masked(0, b"ment\n"))
    await read_until(reader, b"fragment")
    writer.write(masked(1, b'{"cols": 120, "rows": 40}'))
    writer.write(masked(1, b"not json"))
    writer.write(masked(2, b"y" * 200))
    writer.write(masked(2, b"x" * 70000))
    writer.write(masked(8, struct.pack("!H", 1000)))
    assert await read_close(reader) == 1000
    writer.close()


def test_set_winsize() -> None:
    master, slave = os.openpty()
    try:
        relay.set_winsize(master, b'{"cols": 120, "rows": 40}')
        get = struct.unpack("HHHH", fcntl.ioctl(slave, termios.TIOCGWINSZ, b"\0" * 8))
        assert get[:2] == (40, 120)
        for bad in (
            b"{",
            b"[]",
            b'{"cols": 1}',
            b'{"cols": 0, "rows": 5}',
            b'{"cols": 9999, "rows": 5}',
            b'{"cols": "1", "rows": 5}',
        ):
            relay.set_winsize(master, bad)
        get = struct.unpack("HHHH", fcntl.ioctl(slave, termios.TIOCGWINSZ, b"\0" * 8))
        assert get[:2] == (40, 120)
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.parametrize(
    ("frames", "code"),
    [
        (masked(2, b"x", rsv=0x40), 1002),
        (b"\x82\x01x", 1002),  # unmasked
        (masked(3, b"x"), 1002),
        (masked(9, b"x", fin=False), 1002),
        (masked(9, b"x" * 126), 1002),
        (masked(0, b"x"), 1002),
        (masked(2, b"x", fin=False) + masked(2, b"y"), 1002),
        (struct.pack("!BBQ", 0x82, 0xFF, relay.FRAME_CAP + 1), 1009),
        (
            masked(2, b"x" * relay.FRAME_CAP, fin=False) + masked(0, b"y"),
            1009,
        ),
    ],
    # Explicit ids: a 1 MiB payload in the id lands in PYTEST_CURRENT_TEST, which the
    # spawned shell inherits, and E2BIG fails its exec.
    ids=[
        "rsv",
        "unmasked",
        "opcode",
        "fragmented-control",
        "long-control",
        "orphan-continuation",
        "interleaved-data",
        "oversized-frame",
        "oversized-message",
    ],
)
async def test_pty_protocol_errors(server: Any, frames: bytes, code: int) -> None:
    reader, writer = await open_pty(server.port)
    writer.write(frames)
    assert await read_close(reader) == code
    writer.close()


async def test_pty_shell_exit_closes(tmp_path: Path) -> None:
    config = make_config(tmp_path, shell=("sh", "-c", "pwd; echo bye"))
    (Path(config.work_dir)).mkdir()
    r = relay.Relay(config)
    await r.start()
    try:
        reader, writer = await open_pty(r.port)
        seen = await read_until(reader, b"bye")
        assert config.work_dir.encode() in seen
        assert await read_close(reader) == 1000
        writer.close()
    finally:
        await r.close()


async def test_pty_client_drop_kills_a_stubborn_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "HUP_GRACE_S", 0.2)
    pidfile = tmp_path / "pid"
    config = make_config(
        tmp_path, shell=("sh", "-c", f"trap '' HUP; echo $$ > {pidfile}; exec sleep 30")
    )
    r = relay.Relay(config)
    await r.start()
    try:
        _, writer = await open_pty(r.port)
        # Nothing reads the pty, so a big write blocks until the client goes away.
        writer.write(masked(2, b"z" * 200000))
        await asyncio.sleep(0.3)
        writer.close()
        for _ in range(100):
            await asyncio.sleep(0.05)
            if pidfile.exists() and pidfile.read_text().strip():
                pid = int(pidfile.read_text())
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
        else:
            pytest.fail("shell survived the client")
    finally:
        await r.close()


@pytest.mark.parametrize(
    "head",
    [
        b"GET /pty HTTP/1.1\r\n\r\n",
        b"GET /pty HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        b"Sec-WebSocket-Version: 12\r\nSec-WebSocket-Key: "
        + KEY.encode()
        + b"\r\n\r\n",
        b"GET /pty HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: !!!\r\n\r\n",
        b"GET /pty HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: YWJj\r\n\r\n",
    ],
)
async def test_pty_refuses_non_upgrades(server: Any, head: bytes) -> None:
    assert await raw_request(server.port, head) == (
        400,
        {"detail": "not a websocket upgrade"},
    )


async def test_pty_shell_start_failure(tmp_path: Path) -> None:
    r = relay.Relay(make_config(tmp_path, shell=(str(tmp_path / "missing"),)))
    await r.start()
    try:
        status, body = await raw_request(
            r.port,
            b"GET /pty HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
            + KEY.encode()
            + b"\r\n\r\n",
        )
    finally:
        await r.close()
    assert (status, body) == (500, {"detail": "shell failed to start"})


async def test_fd_write_waits_for_a_reader_that_falls_behind() -> None:
    """More than a pipe holds, with nobody reading until the write waits: the
    pty tests only reach this when the shell happens to be slow."""
    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    os.set_blocking(write_fd, False)
    data = os.urandom(1 << 20)
    writing = asyncio.create_task(relay.fd_write(write_fd, data))
    try:
        await asyncio.sleep(0)
        assert not writing.done()
        got = b""
        while len(got) < len(data):
            got += await relay.fd_read(read_fd)
        await writing
        assert got == data
    finally:
        writing.cancel()
        os.close(read_fd)
        os.close(write_fd)


async def test_fd_read_raises_other_errors() -> None:
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    os.close(write_fd)
    with pytest.raises(OSError):
        await relay.fd_read(read_fd)


# --- entry point ---------------------------------------------------------------------


async def test_run_stops_on_event(tmp_path: Path) -> None:
    stop = asyncio.Event()
    stop.set()
    await relay.run(make_config(tmp_path), stop)


def test_main(monkeypatch: pytest.MonkeyPatch) -> None:
    assert relay.main(["--check"]) == 0
    assert relay.main(["--bogus"]) == 2
    seen: list[Any] = []

    async def fake_run(config: Any) -> None:
        seen.append(config)

    monkeypatch.setattr(relay, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["coder-relay"])
    assert relay.main() == 0
    assert seen == [relay.Config(subagent_tap=True)]


async def test_close_drops_live_terminals(tmp_path: Path) -> None:
    r = relay.Relay(make_config(tmp_path))
    await r.start()
    reader, writer = await open_pty(r.port)
    await asyncio.wait_for(r.close(), 5)
    assert await asyncio.wait_for(reader.read(), 5) == b""
    writer.close()


# --- OpenCode's plugin package, from the image (C2b) ----------------------------------


def _seed(tmp_path: Path) -> Path:
    seed = tmp_path / "deps"
    (seed / "node_modules" / "@opencode-ai" / "plugin").mkdir(parents=True)
    (seed / "node_modules" / "@opencode-ai" / "plugin" / "index.js").write_text("x")
    (seed / "package.json").write_text('{"dependencies":{"@opencode-ai/plugin":"1"}}')
    (seed / "package-lock.json").write_text("{}")
    return seed


def test_the_plugin_package_is_seeded_once_onto_the_session_disk(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path, opencode_deps=str(_seed(tmp_path)))
    target = Path(config.home) / ".config" / "opencode"
    target.mkdir(parents=True)
    (target / "opencode.json").write_text("{}")
    assert relay.seed_opencode_deps(config) is True
    assert (target / "node_modules/@opencode-ai/plugin/index.js").read_text() == "x"
    assert (target / "package-lock.json").exists()
    # What was there stays; a second start copies nothing.
    assert (target / "opencode.json").read_text() == "{}"
    assert relay.seed_opencode_deps(config) is False


def test_no_seed_in_the_image_or_a_failed_copy_starts_anyway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path, opencode_deps=str(tmp_path / "missing"))
    assert relay.seed_opencode_deps(config) is False
    config = make_config(tmp_path, opencode_deps=str(_seed(tmp_path)))

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(relay.shutil, "copytree", refuse)
    assert relay.seed_opencode_deps(config) is False


# --- the agent's apt packages, replayed after a restart -------------------------------


def test_the_apt_restore_starts_detached_and_logs_to_the_session_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "restore"
    script.write_text("#!/bin/sh\necho restored\n")
    script.chmod(0o755)
    config = make_config(tmp_path, apt_restore=str(script))
    started: list[dict[str, Any]] = []

    def popen(argv: list[str], **kwargs: Any) -> Any:
        started.append({"argv": argv, **kwargs})
        return SimpleNamespace(wait=lambda: started.append({"reaped": True}))

    monkeypatch.setattr(relay.subprocess, "Popen", popen)
    assert relay.start_apt_restore(config) is True
    assert started[0]["argv"] == [str(script)]
    assert started[0]["start_new_session"] is True
    assert (Path(config.home) / ".coder" / "apt-restore.log").exists()
    for _ in range(100):
        if started[-1] == {"reaped": True}:
            break
        time.sleep(0.01)
    assert started[-1] == {"reaped": True}


def test_no_restore_script_or_a_failed_start_starts_anyway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert relay.start_apt_restore(make_config(tmp_path, apt_restore="/nope")) is False
    script = tmp_path / "restore"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise OSError("no fork")

    monkeypatch.setattr(relay.subprocess, "Popen", refuse)
    config = make_config(tmp_path, apt_restore=str(script))
    assert relay.start_apt_restore(config) is False
