#!/usr/bin/python3
"""The C6 desktop probe, run inside the desktop image under gVisor with no egress.

Installed as /usr/local/bin/coder-desktop-probe. The supervisor runs it once in a
throwaway container (`coder.desktop_probe`, CODER_SESSIONS_PLAN C6a) and reads back the
one JSON line it prints last. It answers what C6b needs before it builds on the desktop:

- whether Chromium's own sandbox runs inside gVisor (`--sandbox on` first), or only
  with `--no-sandbox` (gVisor then the boundary), and why not;
- that a local page loads, a screenshot taken through the MCP server is a valid PNG of
  the expected size, and a click and a typed string driven through it land (the page
  writes what it saw into its title, read back from the window name);
- that the VNC server answers on loopback and not on the container's own address;
- the memory the desktop used, as the sandbox sees it (the supervisor measures the
  host's view beside it).

Stdout carries EXACTLY ONE line, the JSON result, last; everything else goes to stderr.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any

LAUNCHER = os.environ.get("CODER_DESKTOP_LAUNCHER", "/usr/local/bin/coder-desktop")
MCP = os.environ.get("CODER_DESKTOP_MCP", "/usr/local/bin/coder-desktop-mcp")
RUN_DIR = Path(os.environ.get("CODER_DESKTOP_RUN", "/tmp/coder-desktop"))
STATUS_FILE = RUN_DIR / "status.json"
DISPLAY = ":99"
# The same parse as coder_desktop.py's and desktop_mcp.py's (a test holds the three to
# one answer), so the screenshot is checked against the size Xvfb was given.
SIZE_RE = re.compile(r"([0-9]{3,4})x([0-9]{3,4})")
DEFAULT_SIZE = (1280, 800)
MAX_WIDTH = 1920
MAX_HEIGHT = 1200


def screen_size(raw: str | None) -> tuple[int, int]:
    """CODER_DESKTOP_SIZE (`1280x800`) as (width, height); a malformed or oversized
    value is the default rather than a wider screen."""
    match = SIZE_RE.fullmatch(raw or "")
    if match is not None:
        width, height = int(match.group(1)), int(match.group(2))
        if 0 < width <= MAX_WIDTH and 0 < height <= MAX_HEIGHT:
            return width, height
    return DEFAULT_SIZE


SIZE = screen_size(os.environ.get("CODER_DESKTOP_SIZE"))
VNC_PORT = 5900

WINDOW_TIMEOUT_S = 60.0
TITLE_TIMEOUT_S = 10.0
MCP_TIMEOUT_S = 30.0
# A screenshot reply is the largest: the MCP server's 2 MiB PNG cap, base64'd, with room.
MCP_MAX_REPLY = 8 * 1024 * 1024
TYPED = "hello desktop"
MARK = "jbrain-probe"
MAX_ERROR = 600

PAGE = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{MARK}:loaded</title>
<style>
  html, body {{ margin: 0; height: 100%; }}
  #b {{ position: fixed; left: 0; top: 0; width: 50vw; height: 100vh; font-size: 40px; }}
  #t {{ position: fixed; right: 0; top: 0; width: 50vw; height: 100vh; font-size: 40px; }}
</style></head>
<body>
<button id="b" onclick="document.title='{MARK}:clicked'">click</button>
<input id="t" oninput="document.title='{MARK}:typed:'+this.value">
</body></html>
"""


def log(message: str) -> None:
    sys.stderr.write(f"[desktop-probe] {message}\n")
    sys.stderr.flush()


def png_size(data: bytes) -> tuple[int, int] | None:
    """Width and height of a well-formed PNG (every chunk's CRC checked, IEND last), or
    None. Independent of the MCP server's own check, so the probe tests that one."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos, size = 8, None
    while pos + 12 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        end = pos + 12 + length
        if end > len(data):
            return None
        body = data[pos + 8 : pos + 8 + length]
        if zlib.crc32(ctype + body) != struct.unpack(">I", data[end - 4 : end])[0]:
            return None
        if size is None:
            if ctype != b"IHDR" or length != 13:
                return None
            size = struct.unpack(">II", body[:8])
            if 0 in size:
                return None
        pos = end
        if ctype == b"IEND":
            return size if pos == len(data) else None
    return None


def xdotool(*args: str) -> str:
    out = subprocess.run(
        ["xdotool", *args],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        env={**os.environ, "DISPLAY": DISPLAY},
    )
    return out.stdout if out.returncode == 0 else ""


def window_names() -> list[str]:
    return xdotool("search", "--onlyvisible", "--class", "chromium", "getwindowname", "%@").splitlines()


def read_status() -> dict[str, Any]:
    try:
        raw = json.loads(STATUS_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def reason_line(stderr_tail: str) -> str:
    """The line of Chromium's stderr that says why it stopped: the first naming the
    sandbox ("No usable sandbox! ..."), else the last one."""
    lines = [ln.strip() for ln in stderr_tail.splitlines() if ln.strip()]
    for line in lines:
        if "sandbox" in line.lower():
            return line[:400]
    return lines[-1][:400] if lines else ""


def userns_allowed() -> bool | None:
    """Whether this user may create a user namespace, which Chromium's own sandbox needs
    once its setuid helper is not installed."""
    try:
        out = subprocess.run(
            ["unshare", "--user", "--map-root-user", "true"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.returncode == 0


def chromium_state() -> dict[str, Any]:
    child = (read_status().get("children") or {}).get("chromium")
    return child if isinstance(child, dict) else {}


class Launcher:
    def __init__(self, mode: str, url: str) -> None:
        self.proc = subprocess.Popen(
            [LAUNCHER, "--sandbox", mode, "--url", url],
            stdin=subprocess.DEVNULL,
            stdout=sys.stderr,
            stderr=sys.stderr,
            start_new_session=True,
        )

    def wait_for_window(self) -> tuple[bool, str | None]:
        """True once a visible Chromium window carries the page's title; False with why
        when Chromium exited first, the launcher died, or the wait ran out."""
        deadline = time.monotonic() + WINDOW_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                down = read_status().get("down")
                return False, f"the launcher exited {self.proc.returncode}" + (f": {down}" if down else "")
            if any(MARK in name for name in window_names()):
                return True, None
            state = chromium_state()
            if state.get("last_exit") is not None:
                line = reason_line(str(state.get("stderr_tail") or ""))
                return False, f"chromium exited {state.get('last_exit')}: {line}"
            time.sleep(0.5)
        line = reason_line(str(chromium_state().get("stderr_tail") or ""))
        return False, f"no chromium window within {WINDOW_TIMEOUT_S:g}s: {line}"

    def stop(self) -> None:
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()
        kill_strays()
        STATUS_FILE.unlink(missing_ok=True)


STRAYS = ("Xvfb", "matchbox-window-manager", "x11vnc", "chromium")


def kill_strays() -> None:
    """A launcher killed before it stopped its children leaves them running, and a
    leftover Xvfb would hold the display the next attempt needs. The image has no
    pkill, so /proc is read directly."""
    me = os.getpid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            argv0 = (entry / "cmdline").read_bytes().split(b"\0", 1)[0].decode()
        except OSError:
            continue
        if Path(argv0).name in STRAYS or "/chromium/" in argv0:
            with contextlib.suppress(OSError):
                os.kill(int(entry.name), signal.SIGKILL)


class Mcp:
    """A minimal MCP client over the server's stdio, one request at a time. Every reply
    is waited for at most MCP_TIMEOUT_S: a hung server is an error in the report, never
    a probe that prints nothing until the supervisor kills it."""

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [MCP],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            env={**os.environ, "CODER_DESKTOP_DISPLAY": DISPLAY},
        )
        self._next = 0
        self._buf = b""

    def _readline(self, method: str) -> bytes:
        """One line from the server's stdout, read from the descriptor directly so
        select() sees everything that is buffered."""
        assert self.proc.stdout is not None
        fd = self.proc.stdout.fileno()
        deadline = time.monotonic() + MCP_TIMEOUT_S
        while b"\n" not in self._buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"{method}: no reply from the MCP server within {MCP_TIMEOUT_S:g}s")
            ready, _, _ = select.select([fd], [], [], left)
            if not ready:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                raise RuntimeError(f"{method}: the MCP server closed its output")
            self._buf += chunk
            if len(self._buf) > MCP_MAX_REPLY:
                raise RuntimeError(f"{method}: reply over {MCP_MAX_REPLY} bytes")
        line, _, self._buf = self._buf.partition(b"\n")
        return line

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None
        self._next += 1
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
        self.proc.stdin.flush()
        reply = json.loads(self._readline(method))
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error']}")
        return reply["result"]

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}).encode() + b"\n")
        self.proc.stdin.flush()

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def close(self) -> None:
        if self.proc.stdin is not None:
            with contextlib.suppress(OSError):
                self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def wait_title(fragment: str) -> bool:
    deadline = time.monotonic() + TITLE_TIMEOUT_S
    while time.monotonic() < deadline:
        if any(fragment in name for name in window_names()):
            return True
        time.sleep(0.25)
    return False


def check_screenshot(mcp: Mcp) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "bytes": None, "width": None, "height": None, "png_valid": False}
    result = mcp.call("screenshot", {})
    images = [c for c in result.get("content", []) if c.get("type") == "image"]
    if result.get("isError") or len(images) != 1 or images[0].get("mimeType") != "image/png":
        return out
    data = base64.b64decode(images[0].get("data", ""), validate=True)
    out["bytes"] = len(data)
    size = png_size(data)
    if size is not None:
        out["png_valid"] = True
        out["width"], out["height"] = size
    out["ok"] = size == SIZE
    return out


def vnc_banner(host: str) -> bytes | None:
    try:
        with socket.create_connection((host, VNC_PORT), timeout=3) as conn:
            conn.settimeout(3)
            return conn.recv(12)
    except OSError:
        return None


def external_addresses() -> list[str]:
    """Every address the container's hostname resolves to that is not loopback (or
    link-local, which needs a scope to dial): Docker writes the container's address on
    each network into /etc/hosts under it."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, proto=socket.IPPROTO_TCP)
    except OSError:
        return []
    out: list[str] = []
    for _family, _type, _proto, _name, sockaddr in infos:
        addr = str(sockaddr[0])
        if addr.startswith("127.") or addr == "::1" or addr.lower().startswith("fe80:"):
            continue
        if addr not in out:
            out.append(addr)
    return out


def memory_peak() -> int | None:
    """The sandbox's own view of its peak memory (cgroup v2, then v1), if it shows one."""
    for path in ("/sys/fs/cgroup/memory.peak", "/sys/fs/cgroup/memory/memory.max_usage_in_bytes"):
        with contextlib.suppress(OSError, ValueError):
            return int(Path(path).read_text().strip())
    return None


def chromium_version() -> str | None:
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        out = subprocess.run(["chromium", "--version"], capture_output=True, text=True, timeout=30, check=False)
        return out.stdout.strip()[:120] or None
    return None


def probe() -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": False,
        "chromium_version": chromium_version(),
        "userns": userns_allowed(),
        "chromium_sandbox": None,
        "sandbox_error": None,
        "desktop_start_s": None,
        "tools": [],
        "screenshot": None,
        "click_ok": None,
        "type_ok": None,
        "vnc_loopback": None,
        "vnc_external_refused": None,
        "memory_peak_bytes": None,
        "error": None,
    }
    page_dir = Path(tempfile.mkdtemp(prefix="desktop-probe-"))
    page = page_dir / "index.html"
    page.write_text(PAGE)
    url = page.as_uri()
    launcher: Launcher | None = None
    mcp: Mcp | None = None
    try:
        for mode in ("on", "off"):
            start = time.monotonic()
            launcher = Launcher(mode, url)
            up, why = launcher.wait_for_window()
            if up:
                result["chromium_sandbox"] = mode == "on"
                result["desktop_start_s"] = round(time.monotonic() - start, 2)
                break
            log(f"sandbox {mode}: {why}")
            if mode == "on":
                result["sandbox_error"] = (why or "")[:MAX_ERROR]
            else:
                result["error"] = f"the desktop did not come up: {why}"[:MAX_ERROR]
            launcher.stop()
            launcher = None
        if launcher is None:
            return result
        mcp = Mcp()
        mcp.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "coder-desktop-probe", "version": "1"},
            },
        )
        mcp.notify("notifications/initialized")
        result["tools"] = sorted(t["name"] for t in mcp.request("tools/list")["tools"])
        result["screenshot"] = check_screenshot(mcp)
        width, height = SIZE
        click = mcp.call("click", {"x": width // 4, "y": height // 2})
        result["click_ok"] = not click.get("isError") and wait_title(f"{MARK}:clicked")
        mcp.call("click", {"x": 3 * width // 4, "y": height // 2})
        typed = mcp.call("type", {"text": TYPED})
        result["type_ok"] = not typed.get("isError") and wait_title(f"{MARK}:typed:{TYPED}")
        banner = vnc_banner("127.0.0.1")
        result["vnc_loopback"] = banner is not None and banner.startswith(b"RFB ")
        # Unproven is not refused: with no address of its own to try, the check stays
        # None and the probe is not ok.
        addrs = external_addresses()
        if addrs:
            result["vnc_external_refused"] = all(vnc_banner(a) is None for a in addrs)
        else:
            result["error"] = "no non-loopback address to try VNC on; its refusal there is unproven"
        result["memory_peak_bytes"] = memory_peak()
        result["ok"] = bool(
            result["screenshot"]["ok"]
            and result["click_ok"]
            and result["type_ok"]
            and result["vnc_loopback"]
            and result["vnc_external_refused"] is True
        )
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:MAX_ERROR]
    finally:
        if mcp is not None:
            mcp.close()
        if launcher is not None:
            launcher.stop()
    return result


def main() -> int:
    result = probe()
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0 if result["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
