#!/usr/bin/python3
"""coder-desktop: the sandbox's optional desktop (CODER_SESSIONS_PLAN C6).

Installed as /usr/local/bin/coder-desktop in the desktop image. Starts a virtual X
display (Xvfb), a minimal window manager, Chromium and a VNC server bound to the
sandbox's loopback only, and keeps them running: a child that exits is restarted with a
backoff, up to a cap (a child that ran a minute before it died starts the count again);
if Xvfb itself dies, or Chromium exhausts its restarts, everything goes with it and the
launcher exits non-zero with `down` in the status file saying why. SIGTERM stops all of
it. Python's standard library only, like the relay.

The image's root is read-only and HOME is the session disk, so Chromium keeps its
profile under XDG_STATE_HOME and is told not to use /dev/shm (Docker gives a container a
64 MB one, too small for a renderer), writing to the /tmp tmpfs instead.

Chromium's own sandbox is tried first (`--sandbox auto`, the default): if Chromium exits
within EARLY_EXIT_S of a sandboxed start, it is restarted once with `--no-sandbox`, the
sandbox's gVisor container being the boundary then, and the status file says so. `on`
never falls back and `off` never tries; the C6 probe uses both to record which works.

Its state is written to STATUS_FILE (JSON, replaced atomically) for the probe and, from
C6b, the relay: each child's pid, restarts, whether it was given up on, last exit and the
tail of its stderr, and `down` once the desktop is gone. That tail is the sandbox's own
text: data to show, never instructions.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

# CODER_DESKTOP_SIZE, read by screen_size below and by the identical copy in
# desktop_mcp.py (the MCP server's bounds) and desktop_probe.py (the size it expects):
# each is installed as its own script, so they cannot share an import, and a test holds
# the three to the same answers.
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


DISPLAY = os.environ.get("CODER_DESKTOP_DISPLAY", ":99")
DISPLAY_RE = re.compile(r":([0-9]{1,3})")
SIZE = screen_size(os.environ.get("CODER_DESKTOP_SIZE"))
VNC_PORT = 5900
RUN_DIR = Path(os.environ.get("CODER_DESKTOP_RUN", "/tmp/coder-desktop"))
STATUS_FILE = RUN_DIR / "status.json"
X_SOCKET_DIR = Path("/tmp/.X11-unix")
X_LOCK_DIR = Path("/tmp")

X_START_TIMEOUT_S = 20.0
# A sandboxed Chromium that cannot set its sandbox up exits at once; one that lived this
# long got past that, so a later exit is a crash to restart, not a reason to fall back.
EARLY_EXIT_S = 10.0
MAX_RESTARTS = 5
# A child that ran this long before it exited was working: its restart count starts over,
# so a browser that crashes once a day is never given up on in a long session.
STABLE_S = 60.0
RESTART_BACKOFF_S = (1.0, 2.0, 5.0, 10.0, 30.0)
POLL_S = 0.5
STOP_GRACE_S = 5.0
STDERR_TAIL = 2048

URL_RE = re.compile(r"(about:blank|file:///[^\s]*|https?://[^\s]+)")


def chromium_profile() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "coder-desktop" / "chromium"


def xvfb_argv(display: str) -> list[str]:
    width, height = SIZE
    # -nolisten tcp: the display is reachable over its unix socket only, never a port.
    return [
        "Xvfb",
        display,
        "-screen",
        "0",
        f"{width}x{height}x24",
        "-nolisten",
        "tcp",
        "-noreset",
        "-dpi",
        "96",
    ]


def wm_argv() -> list[str]:
    # matchbox keeps one window full-screen at a time, which is all a single browser
    # needs, and draws no title bar the agent would have to reason about.
    return ["matchbox-window-manager", "-use_titlebar", "no", "-use_cursor", "yes"]


def vnc_argv(display: str) -> list[str]:
    """Loopback only (`-localhost` and `-listen 127.0.0.1`, no IPv6): C6b's relay is the
    only reader. No password, because nothing outside the sandbox can reach the port and
    everything inside it is already the sandbox. The clipboard and selection are never
    shared, and x11vnc runs no external command (`-nocmds`)."""
    return [
        "x11vnc",
        "-display",
        display,
        "-rfbport",
        str(VNC_PORT),
        "-localhost",
        "-listen",
        "127.0.0.1",
        "-noipv6",
        "-forever",
        "-shared",
        "-nopw",
        "-norc",
        "-nocmds",
        "-noclipboard",
        "-nosetclipboard",
        "-nosel",
        "-noprimary",
        "-nosetprimary",
        "-noxdamage",
        "-quiet",
    ]


def chromium_argv(url: str, sandbox: bool, profile: Path) -> list[str]:
    width, height = SIZE
    argv = [
        "chromium",
        f"--user-data-dir={profile}",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-features=Translate,MediaRouter,OptimizationHints",
        "--password-store=basic",
        "--disable-gpu",
        "--window-position=0,0",
        f"--window-size={width},{height}",
        "--start-maximized",
    ]
    if not sandbox:
        # `--test-type` drops the "unsupported command-line flag" bar `--no-sandbox` brings:
        # it takes a strip of every screenshot the agent reads and of the owner's view.
        argv += ["--no-sandbox", "--test-type"]
    # `--` ends Chromium's switches, so a URL can never be read as one.
    return [*argv, "--", url]


def clear_stale_display(display: str) -> None:
    """Xvfb refuses a display whose lock file or socket is still there, and a launcher
    killed outright (the probe's second attempt, a SIGKILLed session) leaves both. Only
    this launcher runs an X server here, so either found before it starts is dead."""
    match = DISPLAY_RE.fullmatch(display)
    if match is None:
        return
    number = match.group(1)
    for path in (X_SOCKET_DIR / f"X{number}", X_LOCK_DIR / f".X{number}-lock"):
        with contextlib.suppress(OSError):
            path.unlink()


def clear_profile_locks(profile: Path) -> None:
    """Chromium refuses a profile whose Singleton lock names another host, which every
    re-created container is. Only this launcher runs Chromium on the profile, so a lock
    found at start is a dead one."""
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        with contextlib.suppress(OSError):
            (profile / name).unlink()


class Tail:
    """The last STDERR_TAIL bytes of a child's stderr, read on a thread so a chatty
    child never blocks on a full pipe."""

    def __init__(self, stream: IO[bytes] | None) -> None:
        self._buf = b""
        self._lock = threading.Lock()
        if stream is not None:
            threading.Thread(target=self._read, args=(stream,), daemon=True).start()

    def _read(self, stream: IO[bytes]) -> None:
        with contextlib.suppress(OSError, ValueError):
            for chunk in iter(lambda: stream.read1(4096), b""):  # type: ignore[attr-defined]
                with self._lock:
                    self._buf = (self._buf + chunk)[-STDERR_TAIL:]

    def text(self) -> str:
        with self._lock:
            return self._buf.decode("utf-8", "replace")


Spawn = Callable[[list[str]], "subprocess.Popen[bytes]"]


def spawn(argv: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env={**os.environ, "DISPLAY": DISPLAY},
        start_new_session=True,
    )


class Child:
    def __init__(self, name: str, argv: Callable[[], list[str]]) -> None:
        self.name = name
        self.argv = argv
        self.proc: subprocess.Popen[bytes] | None = None
        self.tail = Tail(None)
        self.started_at = 0.0
        self.restarts = 0
        self.last_exit: int | None = None
        self.next_start = 0.0
        self.gave_up = False

    def as_dict(self) -> dict[str, Any]:
        running = self.proc is not None and self.proc.poll() is None
        return {
            "running": running,
            "pid": self.proc.pid if running and self.proc is not None else None,
            "restarts": self.restarts,
            "last_exit": self.last_exit,
            "gave_up": self.gave_up,
            "stderr_tail": self.tail.text(),
        }


class Desktop:
    """The supervised set. `spawn`, `clock` and `sleep` are injectable for the tests."""

    def __init__(
        self,
        url: str,
        sandbox_mode: str,
        *,
        spawn: Spawn = spawn,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        x_ready: Callable[[], bool] | None = None,
        status_file: Path = STATUS_FILE,
        profile: Path | None = None,
    ) -> None:
        self._spawn = spawn
        self._clock = clock
        self._sleep = sleep
        self._status_file = status_file
        self._profile = profile or chromium_profile()
        self._x_ready = x_ready or self._x_socket_ready
        self.sandbox_mode = sandbox_mode
        self.chromium_sandbox = sandbox_mode != "off"
        self.fallback_reason: str | None = None
        self.down: str | None = None
        self.stopping = False
        self.xvfb = Child("xvfb", lambda: xvfb_argv(DISPLAY))
        self.wm = Child("wm", wm_argv)
        self.vnc = Child("vnc", lambda: vnc_argv(DISPLAY))
        self.chromium = Child(
            "chromium", lambda: chromium_argv(url, self.chromium_sandbox, self._profile)
        )
        self.children = [self.xvfb, self.wm, self.vnc, self.chromium]

    @staticmethod
    def _x_socket_ready() -> bool:
        match = DISPLAY_RE.fullmatch(DISPLAY)
        return match is not None and (X_SOCKET_DIR / f"X{match.group(1)}").exists()

    def _start(self, child: Child) -> None:
        if child is self.xvfb:
            clear_stale_display(DISPLAY)
        if child is self.chromium:
            self._profile.mkdir(parents=True, exist_ok=True)
            clear_profile_locks(self._profile)
        child.proc = self._spawn(child.argv())
        child.tail = Tail(child.proc.stderr)
        child.started_at = self._clock()

    def start(self) -> bool:
        """Xvfb first, and nothing else until its socket exists; False if it never came."""
        self._start(self.xvfb)
        deadline = self._clock() + X_START_TIMEOUT_S
        while not self._x_ready():
            if self.xvfb.proc is not None and self.xvfb.proc.poll() is not None:
                return False
            if self._clock() >= deadline:
                return False
            self._sleep(0.1)
        for child in (self.wm, self.vnc, self.chromium):
            self._start(child)
        self.write_status()
        return True

    def tick(self) -> bool:
        """One supervision pass; False when the desktop is gone (Xvfb died, or Chromium
        was given up on: a desktop with no browser is no use to the agent)."""
        now = self._clock()
        changed = False
        for child in self.children:
            proc = child.proc
            if proc is not None and proc.poll() is not None:
                child.last_exit = proc.returncode
                child.proc = None
                changed = True
                if child is self.xvfb:
                    self.down = f"xvfb exited {proc.returncode}"
                    self.write_status()
                    return False
                if now - child.started_at >= STABLE_S:
                    child.restarts = 0
                if self._fall_back(child, now):
                    child.next_start = now
                elif child.restarts >= MAX_RESTARTS:
                    child.gave_up = True
                    if child is self.chromium:
                        self.down = (
                            f"chromium gave up after {MAX_RESTARTS} restarts "
                            f"(last exit {proc.returncode})"
                        )
                        self.write_status()
                        return False
                    continue
                else:
                    child.next_start = now + RESTART_BACKOFF_S[child.restarts]
                    child.restarts += 1
            if child.proc is None and not child.gave_up and now >= child.next_start:
                self._start(child)
                changed = True
        if changed:
            self.write_status()
        return True

    def _fall_back(self, child: Child, now: float) -> bool:
        if (
            child is not self.chromium
            or self.sandbox_mode != "auto"
            or not self.chromium_sandbox
            or now - child.started_at > EARLY_EXIT_S
        ):
            return False
        self.chromium_sandbox = False
        self.fallback_reason = (
            f"chromium exited {child.last_exit} within {EARLY_EXIT_S:g}s of a sandboxed "
            f"start: {child.tail.text()[-400:]}"
        )
        return True

    def stop(self) -> None:
        self.stopping = True
        for child in reversed(self.children):
            if child.proc is not None and child.proc.poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(child.proc.pid, signal.SIGTERM)
        deadline = self._clock() + STOP_GRACE_S
        for child in reversed(self.children):
            if child.proc is None:
                continue
            try:
                child.proc.wait(timeout=max(0.0, deadline - self._clock()))
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    os.killpg(child.proc.pid, signal.SIGKILL)
                child.proc.wait()

    def status(self) -> dict[str, Any]:
        width, height = SIZE
        return {
            "pid": os.getpid(),
            "display": DISPLAY,
            "size": [width, height],
            "vnc_port": VNC_PORT,
            "sandbox_mode": self.sandbox_mode,
            "chromium_sandbox": self.chromium_sandbox,
            "fallback_reason": self.fallback_reason,
            "down": self.down,
            "children": {c.name: c.as_dict() for c in self.children},
        }

    def write_status(self) -> None:
        with contextlib.suppress(OSError):
            self._status_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self._status_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.status()))
            tmp.replace(self._status_file)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="coder-desktop")
    parser.add_argument("--sandbox", choices=("auto", "on", "off"), default="auto")
    parser.add_argument("--url", default="about:blank")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if not URL_RE.fullmatch(args.url):
        parser.error("--url must be about:blank, a file:/// path or an http(s) URL")
    if not DISPLAY_RE.fullmatch(DISPLAY):
        parser.error("CODER_DESKTOP_DISPLAY must look like :99")
    return args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.check:
        # The image build runs this, so a launcher that does not load fails the build.
        sys.stdout.write(" ".join(chromium_argv(args.url, True, chromium_profile())) + "\n")
        return 0
    desktop = Desktop(args.url, args.sandbox)

    def _on_signal(_sig: int, _frame: object) -> None:
        desktop.stopping = True

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    if not desktop.start():
        desktop.stop()
        sys.stderr.write("coder-desktop: Xvfb did not start\n")
        return 1
    alive = True
    while alive and not desktop.stopping:
        time.sleep(POLL_S)
        alive = desktop.tick()
    # Asked to stop is a clean exit; the desktop dying under us is not.
    asked = desktop.stopping
    desktop.stop()
    desktop.write_status()
    return 0 if asked else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
