"""The relay's desktop half (CODER_SESSIONS_PLAN C6b): the launcher kept running beside
it, and the config overlay handed to the agent."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import importlib.util
import json
import struct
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
OVERLAY = (
    Path(__file__).resolve().parents[2]
    / "deploy"
    / "coder"
    / "desktop"
    / "opencode-desktop.json"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("coder_relay_desktop", RELAY_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["coder_relay_desktop"] = module
    spec.loader.exec_module(module)
    return module


relay = _load()
# Kept before any test patches asyncio.sleep (the relay's module is the same asyncio).
_sleep = asyncio.sleep

# Prints the overlay it was handed, then waits to be killed.
AGENT = r"""
import json, os, sys
overlay = os.environ.get("OPENCODE_CONFIG_CONTENT")
sys.stdout.write(json.dumps({"overlay": overlay}) + "\n")
sys.stdout.flush()
sys.stdin.read()
"""


def script(tmp_path: Path, name: str, body: str) -> tuple[str, ...]:
    path = tmp_path / name
    path.write_text(body)
    return (sys.executable, str(path))


def config(tmp_path: Path, **overrides: Any) -> Any:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    base: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": 0,
        "home": str(home),
        "work_dir": str(home / "work"),
        "acp": script(tmp_path, "agent.py", AGENT),
    }
    base.update(overrides)
    return relay.Config(**base)


async def until(check: Any, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not check():
        assert asyncio.get_running_loop().time() < deadline, "timed out"
        await _sleep(0.01)


# --- the overlay ----------------------------------------------------------------------


def test_the_checked_in_overlay_adds_the_mcp_server_and_image_input_only() -> None:
    data = json.loads(OVERLAY.read_text())
    assert data == {
        # The session's own model sees screenshots (C6b); coder-small and `attachment`
        # stay as the image's config has them.
        "provider": {
            "jbrain": {
                "models": {
                    "{env:CODER_MODEL}": {
                        "modalities": {"input": ["text", "image"], "output": ["text"]}
                    }
                }
            }
        },
        "mcp": {
            "desktop": {
                "type": "local",
                "command": ["/usr/local/bin/coder-desktop-mcp"],
                "enabled": True,
            }
        },
    }
    assert len(OVERLAY.read_bytes()) <= relay.DESKTOP_CONFIG_CAP


def test_no_overlay_without_the_desktop(tmp_path: Path) -> None:
    assert relay.desktop_overlay(config(tmp_path, desktop_config=str(OVERLAY))) is None


def test_the_overlay_is_read_whole(tmp_path: Path) -> None:
    got = relay.desktop_overlay(
        config(tmp_path, desktop=("x",), desktop_config=str(OVERLAY))
    )
    assert got == OVERLAY.read_text()


@pytest.mark.parametrize(
    "content",
    [None, b"{not json", b"[1, 2]", b"\xff\xfe", b"{}" + b" " * (16 * 1024)],
    ids=["missing", "malformed", "not-an-object", "not-utf8", "oversize"],
)
def test_a_bad_overlay_is_left_out(
    tmp_path: Path, content: bytes | None, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "overlay.json"
    if content is not None:
        path.write_bytes(content)
    got = relay.desktop_overlay(
        config(tmp_path, desktop=("x",), desktop_config=str(path))
    )
    assert got is None
    assert "desktop config left out" in caplog.text


@pytest.mark.parametrize("desktop", [True, False])
async def test_the_agent_gets_the_overlay_only_in_a_desktop_session(
    tmp_path: Path, desktop: bool
) -> None:
    agent = relay.Agent(
        config(
            tmp_path,
            desktop=("x",) if desktop else (),
            desktop_config=str(OVERLAY),
        )
    )
    await agent.ensure()
    try:
        await until(lambda: agent.buffer.since(0)[1:])
        line = json.loads(agent.buffer.since(0)[1][2])
    finally:
        await agent.stop()
    assert line == {"overlay": OVERLAY.read_text() if desktop else None}


# --- the launcher ---------------------------------------------------------------------


async def test_a_launcher_that_exits_is_started_again(tmp_path: Path) -> None:
    desktop = relay.Desktop(
        script(tmp_path, "quit.py", "raise SystemExit(3)"), backoff=(0.01,)
    )
    desktop.start()
    await until(lambda: desktop.starts >= 3)
    await desktop.stop()
    assert desktop.task is not None and desktop.task.done()


async def test_the_backoff_climbs_and_a_stable_run_resets_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        await _sleep(0)

    monkeypatch.setattr(relay.asyncio, "sleep", fake_sleep)
    desktop = relay.Desktop(
        script(tmp_path, "quit.py", "raise SystemExit(1)"), backoff=(1.0, 2.0, 3.0)
    )
    desktop.start()
    await until(lambda: len(delays) >= 4)
    monkeypatch.setattr(relay, "DESKTOP_STABLE_S", 0.0)
    count = len(delays)
    await until(lambda: len(delays) >= count + 2)
    await desktop.stop()
    assert delays[:4] == [1.0, 2.0, 3.0, 3.0]
    assert delays[count : count + 2] == [1.0, 1.0]


async def test_a_launcher_that_cannot_start_is_retried(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    desktop = relay.Desktop((str(tmp_path / "missing"),), backoff=(0.01,))
    desktop.start()
    await until(lambda: caplog.text.count("FileNotFoundError") >= 2)
    await desktop.stop()
    assert desktop.starts == 0


async def test_stop_terminates_a_running_launcher(tmp_path: Path) -> None:
    desktop = relay.Desktop(
        script(tmp_path, "run.py", "import time\ntime.sleep(60)"), backoff=(0.01,)
    )
    desktop.start()
    await until(lambda: desktop.starts == 1)
    await desktop.stop()
    assert desktop.proc is not None and desktop.proc.returncode is not None
    # A second stop finds nothing left to stop.
    await desktop.stop()


async def test_stop_kills_a_launcher_that_ignores_sigterm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "DESKTOP_STOP_S", 0.2)
    ready = tmp_path / "ready"
    body = (
        "import pathlib, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(ready)!r}).touch()\n"
        "time.sleep(60)\n"
    )
    desktop = relay.Desktop(script(tmp_path, "stubborn.py", body), backoff=(0.01,))
    desktop.start()
    await until(ready.exists)
    await desktop.stop()
    assert desktop.proc is not None and desktop.proc.returncode == -9


async def test_stop_before_start_is_a_no_op() -> None:
    await relay.Desktop(("x",)).stop()


async def test_the_relay_runs_the_desktop_only_when_configured(tmp_path: Path) -> None:
    plain = relay.Relay(config(tmp_path))
    await plain.start()
    assert plain.desktop is None
    await plain.close()

    marker = tmp_path / "started"
    launcher = script(
        tmp_path,
        "launcher.py",
        f"import pathlib, time\npathlib.Path({str(marker)!r}).touch()\ntime.sleep(60)",
    )
    with_desktop = relay.Relay(config(tmp_path, desktop=launcher))
    await with_desktop.start()
    await until(marker.exists)
    await with_desktop.close()
    assert with_desktop.desktop is not None
    proc = with_desktop.desktop.proc
    assert proc is not None and proc.returncode is not None


def test_main_reads_the_desktop_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    async def fake_run(cfg: Any) -> None:
        seen.append(cfg)

    monkeypatch.setattr(relay, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["coder-relay"])
    monkeypatch.setenv("CODER_DESKTOP", "1")
    assert relay.main() == 0
    monkeypatch.setenv("CODER_DESKTOP", "yes")
    assert relay.main() == 0
    tapped = relay.Config(subagent_tap=True)
    assert seen == [dataclasses.replace(tapped, desktop=relay.DESKTOP_ARGV), tapped]


# --- /vnc -----------------------------------------------------------------------------

KEY = base64.b64encode(b"v" * 16).decode()
UPGRADE = (
    "GET /vnc HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
    f"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {KEY}\r\n\r\n"
).encode()


def masked(opcode: int, payload: bytes) -> bytes:
    mask = b"\x01\x02\x03\x04"
    head = struct.pack("!BB", 0x80 | opcode, 0x80 | len(payload))
    return head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload))


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    b0, b1 = await asyncio.wait_for(reader.readexactly(2), 5)
    n = b1 & 0x7F
    if n == 126:
        (n,) = struct.unpack("!H", await reader.readexactly(2))
    return b0 & 0x0F, await reader.readexactly(n)


class FakeVnc:
    """A VNC server that greets, then echoes what it is sent back reversed."""

    def __init__(self) -> None:
        self.server: asyncio.Server | None = None
        self.received = b""

    async def start(self) -> tuple[str, int]:
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        return "127.0.0.1", self.server.sockets[0].getsockname()[1]

    async def serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writer.write(b"RFB 003.008\n")
        while data := await reader.read(1024):
            self.received += data
            if data == b"bye":
                break
            writer.write(data[::-1])
        writer.close()


async def desktop_relay(tmp_path: Path, vnc: tuple[str, int]) -> Any:
    launcher = script(tmp_path, "launcher.py", "import time\ntime.sleep(60)")
    r = relay.Relay(config(tmp_path, desktop=launcher))
    r.vnc_addr = vnc
    await r.start()
    return r


async def upgrade(
    port: int,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(UPGRADE)
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    return reader, writer, head


async def test_vnc_is_not_found_without_the_desktop(tmp_path: Path) -> None:
    r = relay.Relay(config(tmp_path))
    await r.start()
    try:
        _, writer, head = await upgrade(r.port)
        assert head.startswith(b"HTTP/1.1 404 ")
        writer.close()
    finally:
        await r.close()


async def test_vnc_carries_bytes_both_ways(tmp_path: Path) -> None:
    fake = FakeVnc()
    r = await desktop_relay(tmp_path, await fake.start())
    try:
        reader, writer, head = await upgrade(r.port)
        assert head.startswith(b"HTTP/1.1 101 ")
        assert relay.ws_accept(KEY).encode() in head
        assert await read_frame(reader) == (2, b"RFB 003.008\n")
        writer.write(masked(2, b"abc"))
        assert await read_frame(reader) == (2, b"cba")
        writer.write(masked(8, struct.pack("!H", 1000)))
        assert await read_frame(reader) == (8, struct.pack("!H", 1000))
        writer.close()
    finally:
        await r.close()
        assert fake.server is not None
        fake.server.close()


async def test_vnc_refuses_a_text_frame(tmp_path: Path) -> None:
    fake = FakeVnc()
    r = await desktop_relay(tmp_path, await fake.start())
    try:
        reader, writer, _ = await upgrade(r.port)
        await read_frame(reader)
        writer.write(masked(1, b"text"))
        assert await read_frame(reader) == (8, struct.pack("!H", 1003))
        writer.close()
    finally:
        await r.close()
        assert fake.server is not None
        fake.server.close()
    assert fake.received == b""


async def test_vnc_ends_when_the_server_does(tmp_path: Path) -> None:
    fake = FakeVnc()
    r = await desktop_relay(tmp_path, await fake.start())
    try:
        reader, writer, _ = await upgrade(r.port)
        await read_frame(reader)
        writer.write(masked(2, b"bye"))
        assert await read_frame(reader) == (8, struct.pack("!H", 1000))
        writer.close()
    finally:
        await r.close()
        assert fake.server is not None
        fake.server.close()


async def test_vnc_is_a_502_while_nothing_listens(tmp_path: Path) -> None:
    probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    free = probe.sockets[0].getsockname()[1]
    probe.close()
    await probe.wait_closed()
    r = await desktop_relay(tmp_path, ("127.0.0.1", free))
    try:
        _, writer, head = await upgrade(r.port)
        assert head.startswith(b"HTTP/1.1 502 ")
        writer.close()
    finally:
        await r.close()


# --- the model's window ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "window"),
    [
        ("262144", 262144),
        (str(1 << 20), 1 << 20),
        (None, None),
        ("", None),
        ("lots", None),
        ("4095", None),
        (str((1 << 20) + 1), None),
    ],
)
def test_the_window_is_read_within_the_supervisor_s_bounds(
    raw: str | None, window: int | None
) -> None:
    assert relay.parse_context(raw) == window


WINDOW = {"limit": {"context": 1 << 20, "output": 32768}}
MODEL = "qwen4-35b-a3b"


def test_the_window_alone_overlays_the_session_model(tmp_path: Path) -> None:
    got = relay.agent_overlay(config(tmp_path, model=MODEL, context=1 << 20))
    assert json.loads(got) == {"provider": {"jbrain": {"models": {MODEL: WINDOW}}}}


def test_a_small_window_keeps_room_for_the_prompt(tmp_path: Path) -> None:
    got = relay.agent_overlay(config(tmp_path, model=MODEL, context=32768))
    limit = json.loads(got)["provider"]["jbrain"]["models"][MODEL]["limit"]
    assert limit == {"context": 32768, "output": 8192}


def test_the_window_merges_into_the_desktop_overlay(tmp_path: Path) -> None:
    got = relay.agent_overlay(
        config(
            tmp_path,
            desktop=("x",),
            desktop_config=str(OVERLAY),
            model=MODEL,
            context=1 << 20,
        )
    )
    data = json.loads(got)
    models = data["provider"]["jbrain"]["models"]
    assert models[MODEL] == WINDOW
    assert models["{env:CODER_MODEL}"]["modalities"]["input"] == ["text", "image"]
    assert "desktop" in data["mcp"]


@pytest.mark.parametrize("model", ["", "-bad", "a/b"])
def test_no_window_without_a_checked_model(tmp_path: Path, model: str) -> None:
    assert relay.agent_overlay(config(tmp_path, model=model, context=1 << 20)) is None


def test_no_window_and_no_desktop_is_no_overlay(tmp_path: Path) -> None:
    assert relay.agent_overlay(config(tmp_path)) is None
