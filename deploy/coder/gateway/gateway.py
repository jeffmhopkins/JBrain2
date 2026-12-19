"""The per-session Coder gateway, `jbc-<sid>-gw` (CODER_SESSIONS_PLAN §3 step 5).

The sandbox's only peer. It holds the session's model token, so it is the standard
library only, and it trusts nothing the sandbox sends:

- `:8080` serves an exact allowlist of four method+path pairs and maps each onto a
  constant api path; the request path is never joined into a URL. Credential and
  forwarding headers are dropped and the session's bearer added. Bodies are capped,
  each lane allows one request in flight and four waiting, and the api's answer is
  read at full speed into a capped buffer so the sandbox's read speed never sets how
  long the api (and the box-wide swap lock behind it) is busy.
- `:3128` is a forward proxy that only ever dials `coder-egress`: CONNECT and
  absolute-URI requests pass through byte for byte; the gateway resolves no target.
  Uploads (sandbox toward egress) are rate-capped per session here, because Squid's
  client_delay_pools measured no cap on them on the box.

- `CODER_CORE_IP:8090` (a session's gateway only) is the api's way in. Every request
  must carry the session's relay secret in `X-Coder-Relay` (compared in constant time,
  never forwarded; the sandbox never sees it). `POST /relay/cmd` goes to the relay's
  one-shot `/cmd`, `POST /relay/upload` (a chat attachment) to its `/upload`; `GET /pty` is a WebSocket relayed frame by frame with a frame cap,
  a per-session byte rate and a socket cap, so those hold even if the api's regress.
  `POST /egress/cut` closes every open `:3128` connection and refuses new ones for
  CUT_HOLD_S: coder-egress takes a narrowed network mode (C2b) only for new connections,
  and only once its reload is live, so the api cuts the tunnels already open (twice).
  `GET /relay` (C3) is the ACP bridge's WebSocket, relayed like `/pty` with its own
  frame cap (an ACP line can be 8 MiB) and a per-session byte and frame budget, so an
  agent cannot flood the api whatever the runner does. `/preview/<port>/...` (ports
  5173-5199, GET/HEAD/POST) reaches the relay's preview proxy with the owner's browser
  headers stripped. `GET /vnc` (C6b, a desktop session's gateway only; a 404 otherwise)
  is the desktop's VNC stream for the owner's viewer, relayed like `/pty` with its own
  socket cap, frame cap and per-session byte and frame budget. `POST /relay/desktop` (a
  desktop session's gateway only) is one of the desktop's tools for Jerv, relayed to the
  relay's `/desktop` like `/relay/cmd` (docs/plans/JERV_DESKTOP_PLAN.md D1).

Holds (C3): a `/llm` request the api answers `503 X-Coder-Hold: update|reattach|busy`,
or cannot be reached for, is retried every `hold_retry_s` up to a 3-hour backstop; any
other 503 for 2 minutes at most. Only a request with no response started is held, so
OpenCode sees a slow completion instead of an error while the box updates or the runner
returns.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import signal
import socket
import sys
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

log = logging.getLogger("coder-gw")

HTTP_PORT = 8080
PROXY_PORT = 3128
CORE_PORT = 8090
RELAY_PORT = 7000
RELAY_HEADER = "x-coder-relay"
# After a cut, new :3128 connections are refused this long: coder-egress's `squid -k
# reconfigure` returns before the narrowed lists are live, and a CONNECT checked in
# between would pass under the old ones and stay open. The api cuts again once it ends.
CUT_HOLD_S = 5.0
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
# The reasons the api marks a transient refusal with; the gateway holds the request.
HOLD_REASONS = frozenset({"update", "reattach", "busy"})
PREVIEW_PORTS = range(5173, 5200)
_PREVIEW_TARGET = re.compile(r"/preview/([0-9]{4})(/[^?#]*)?(\?[^#]*)?")

# (method, sandbox path) -> (api path, lane). Exact keys: anything else is refused.
ROUTES: dict[tuple[str, str], tuple[str, str]] = {
    ("POST", "/llm/v1/chat/completions"): ("/api/coder/llm/v1/chat/completions", "llm"),
    ("GET", "/llm/v1/models"): ("/api/coder/llm/v1/models", "llm"),
    ("POST", "/mcp"): ("/api/coder/mcp", "mcp"),
    # The MCP client's long-lived SSE stream gets its own lane so it can never starve
    # tool-call POSTs, and is capped at one.
    ("GET", "/mcp"): ("/api/coder/mcp", "mcp_stream"),
}
KNOWN_PATHS = frozenset(path for _, path in ROUTES)

# Inbound headers never forwarded: credentials, forwarding claims, and hop-by-hop or
# framing headers the gateway sets itself (so the sandbox cannot smuggle a second
# request past the api's parser).
DROP_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "x-real-ip",
        "forwarded",
        "via",
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "te",
        "trailer",
        "upgrade",
        "expect",
    }
)
DROP_PREFIXES = ("x-forwarded-", "x-jbrain-", "x-coder-", "proxy-")
# Toward the sandbox, nothing that identifies the owner or their browser either.
CORE_DROP_HEADERS = DROP_HEADERS | {"referer"}
CORE_DROP_PREFIXES = (*DROP_PREFIXES, "cf-", "sec-websocket-")

_TOKEN_CHARS = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_BAD_VALUE_CHARS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_SID = re.compile(r"[a-z0-9]{11}")
_MODEL_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_WS_KEY = re.compile(r"[A-Za-z0-9+/]{22}==")
_HOST = re.compile(
    r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
)
_PROXY_LINE = re.compile(
    rb"(CONNECT [^\s/]+:[0-9]{1,5}|(?!CONNECT )[A-Z]{1,16} [A-Za-z][A-Za-z0-9+._-]*://\S+)"
    rb" HTTP/1\.[01]\r?\n"
)
_CHUNK_SIZE_LINE = re.compile(rb"([0-9A-Fa-f]{1,8})(;[^\r\n]*)?\r\n")

REASONS = {
    400: "Bad Request",
    401: "Unauthorized",
    404: "Not Found",
    405: "Method Not Allowed",
    408: "Request Timeout",
    413: "Content Too Large",
    417: "Expectation Failed",
    429: "Too Many Requests",
    431: "Request Header Fields Too Large",
    502: "Bad Gateway",
    503: "Service Unavailable",
}


class ConfigError(ValueError):
    """The supervisor handed the gateway an env it must not start with."""


class HttpError(Exception):
    """A refusal answered before any response byte has gone to the sandbox. `overflow`
    answers in OpenAI's context-overflow shape instead, which OpenCode compacts on."""

    def __init__(self, status: int, detail: str, *, overflow: bool = False) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.overflow = overflow


class _Cut(Exception):
    """The sandbox connection is dropped mid-response (too slow, or over the cap)."""


@dataclass(frozen=True)
class Config:
    sid: str
    model_token: str
    api_host: str
    api_port: int
    egress_host: str
    egress_port: int
    listen_ip: str
    # A session's gateway only; the smoke's runs without the coder_core listener.
    relay_secret: str | None = None
    sandbox_ip: str | None = None
    core_ip: str | None = None
    relay_port: int = RELAY_PORT
    # A desktop session's (C6b): OpenCode resends every screenshot in the history.
    desktop: bool = False


@dataclass(frozen=True)
class Limits:
    """Every cap and timeout; fixed in production, shrunk by the tests."""

    llm_body: int = 8 * 1024 * 1024
    # A desktop session's history carries its screenshots (C6b), so its completions are
    # larger; fewer of them may wait, so the bodies held stay inside the gateway's 256 MB.
    desktop_llm_body: int = 24 * 1024 * 1024
    desktop_llm_waiting: int = 2
    mcp_body: int = 256 * 1024
    response_cap: int = 32 * 1024 * 1024
    head_bytes: int = 16 * 1024
    max_headers: int = 64
    in_flight: int = 1
    waiting: int = 4
    stream_in_flight: int = 1
    http_conns: int = 32
    proxy_conns: int = 64
    # The slowest read speed a sandbox may have while data waits for it, plus a fixed
    # grace per chunk so a reader that is merely scheduled late is not cut.
    min_read_rate: int = 64 * 1024
    read_grace_s: float = 1.0
    finish_after_upstream_s: float = 30.0
    head_timeout_s: float = 30.0
    body_timeout_s: float = 120.0
    connect_timeout_s: float = 10.0
    chunk: int = 64 * 1024
    # The socket send buffer towards the sandbox: small, so a stalled reader shows up
    # as a stalled drain within a chunk or two instead of after megabytes of kernel
    # buffering.
    send_buffer: int = 64 * 1024
    # Bytes a client may send after its request before it is treated as abuse.
    trailing_bytes: int = 64 * 1024
    # Per-session upload cap through :3128, shared by all of the session's proxy
    # connections. Squid's client_delay_pools did not hold uploads (48 MB/s measured),
    # so this bucket is what bounds how fast a sandbox can push data off the box.
    upload_rate: int = 1024 * 1024
    upload_burst: int = 256 * 1024
    # The coder_core side. A frame (not a message) over the cap ends the socket; the
    # byte rate is per session, shared by all its pty sockets, in each direction.
    core_conns: int = 16
    cmd_body: int = 64 * 1024
    # A file the owner attached in the chat, on its way to the relay's `/upload`: the
    # api's own per-file cap, held in memory one request at a time per core connection.
    upload_body: int = 25 * 1024 * 1024
    pty_sockets: int = 4
    pty_frame: int = 1024 * 1024
    pty_rate: int = 1024 * 1024
    pty_burst: int = 256 * 1024
    # `/relay`: one ACP line can be 8 MiB, so its frame cap is the line limit plus the
    # relay's 9-byte header; the budget is per session, in each direction.
    relay_sockets: int = 2
    relay_frame: int = 8 * 1024 * 1024 + 16
    relay_rate: int = 8 * 1024 * 1024
    relay_burst: int = 16 * 1024 * 1024
    relay_frame_rate: int = 500
    relay_frame_burst: int = 4000
    # `/vnc`: the relay frames each read of at most 64 KiB, and noVNC's own messages are
    # small, so the frame cap is generous. Downstream carries the screen and gets the
    # larger budget; upstream is keys, pointer and update requests.
    vnc_sockets: int = 2
    vnc_frame: int = 256 * 1024
    vnc_rate_out: int = 8 * 1024 * 1024
    vnc_burst_out: int = 16 * 1024 * 1024
    vnc_rate_in: int = 256 * 1024
    vnc_burst_in: int = 256 * 1024
    vnc_frame_rate: int = 500
    vnc_frame_burst: int = 2000
    preview_body: int = 1024 * 1024
    # Holds on `/llm`: the retry period, the backstop for a marked hold or an
    # unreachable api, and the backstop for an unmarked 503.
    hold_retry_s: float = 5.0
    hold_backstop_s: float = 3 * 3600.0
    plain_hold_s: float = 120.0


def _host_port(value: str, what: str) -> tuple[str, int]:
    host, sep, port = value.rpartition(":")
    if not sep or not _HOST.fullmatch(host) or not port.isdigit() or len(port) > 5:
        raise ConfigError(f"{what} must be host:port")
    number = int(port)
    if not 0 < number < 65536:
        raise ConfigError(f"{what} port out of range")
    return host, number


def load_config(env: Mapping[str, str]) -> Config:
    """Validate the five env inputs; any doubt is a refusal to start (fail closed)."""
    sid = env.get("CODER_SID", "")
    if not _SID.fullmatch(sid):
        raise ConfigError("CODER_SID invalid")
    token = env.get("CODER_MODEL_TOKEN", "")
    if not _MODEL_TOKEN.fullmatch(token):
        raise ConfigError("CODER_MODEL_TOKEN invalid")
    api_url = env.get("CODER_API_URL", "")
    if not api_url.startswith("http://"):
        raise ConfigError("CODER_API_URL must be http://host:port")
    api_host, api_port = _host_port(api_url.removeprefix("http://"), "CODER_API_URL")
    egress_host, egress_port = _host_port(env.get("CODER_EGRESS", ""), "CODER_EGRESS")
    try:
        listen = ipaddress.IPv4Address(env.get("CODER_LISTEN_IP", ""))
    except ValueError as exc:
        raise ConfigError("CODER_LISTEN_IP must be an IPv4 address") from exc
    if listen.is_unspecified:
        raise ConfigError("CODER_LISTEN_IP must name one interface")
    core = _core_config(env)
    desktop = env.get("CODER_DESKTOP", "")
    if desktop not in ("", "1"):
        raise ConfigError("CODER_DESKTOP must be 1 or unset")
    return Config(
        sid,
        token,
        api_host,
        api_port,
        egress_host,
        egress_port,
        str(listen),
        *core,
        desktop=desktop == "1",
    )


def _ipv4(env: Mapping[str, str], name: str) -> str:
    try:
        ip = ipaddress.IPv4Address(env.get(name, ""))
    except ValueError as exc:
        raise ConfigError(f"{name} must be an IPv4 address") from exc
    if ip.is_unspecified:
        raise ConfigError(f"{name} must name one address")
    return str(ip)


def _core_config(env: Mapping[str, str]) -> tuple[str | None, str | None, str | None]:
    """All three coder_core inputs or none: half a listener would fail open or not
    at all, so either is a refusal to start."""
    names = ("CODER_RELAY_SECRET", "CODER_SANDBOX_IP", "CODER_CORE_IP")
    present = [name in env for name in names]
    if not any(present):
        return None, None, None
    if not all(present):
        raise ConfigError(
            "CODER_RELAY_SECRET, CODER_SANDBOX_IP, CODER_CORE_IP go together"
        )
    secret = env["CODER_RELAY_SECRET"]
    if not _MODEL_TOKEN.fullmatch(secret):
        raise ConfigError("CODER_RELAY_SECRET invalid")
    return secret, _ipv4(env, "CODER_SANDBOX_IP"), _ipv4(env, "CODER_CORE_IP")


@dataclass
class Request:
    method: str
    target: str
    headers: list[tuple[str, str]]


def parse_head(raw: bytes, limits: Limits) -> Request:
    """Parse a request head strictly; refuse anything a lenient parser might misread."""
    lines = raw.decode("latin-1").split("\r\n")[:-2]
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[2] not in ("HTTP/1.1", "HTTP/1.0"):
        raise HttpError(400, "bad request line")
    method, target, _ = parts
    if not _TOKEN_CHARS.fullmatch(method) or _BAD_VALUE_CHARS.search(target):
        raise HttpError(400, "bad request line")
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        # No obs-fold, no whitespace before the colon, no bare CR/LF or NUL anywhere.
        if (
            not sep
            or not _TOKEN_CHARS.fullmatch(name)
            or _BAD_VALUE_CHARS.search(value)
        ):
            raise HttpError(400, "bad header")
        headers.append((name, value.strip(" \t")))
    if len(headers) > limits.max_headers:
        raise HttpError(431, "too many headers")
    return Request(method, target, headers)


def _check_target(target: str) -> None:
    lowered = target.lower()
    if "\\" in target or any(enc in lowered for enc in ("%2e", "%2f", "%5c")):
        raise HttpError(400, "encoded path characters refused")
    if not target.startswith("/") or "?" in target or "#" in target:
        raise HttpError(400, "only an exact origin-form path is accepted")
    if any(seg in (".", "..") for seg in target.split("/")):
        raise HttpError(400, "dot segments refused")


def route_for(method: str, target: str) -> tuple[str, str]:
    """Map an allowlisted (method, path) to (api path, lane); refuse everything else."""
    _check_target(target)
    route = ROUTES.get((method, target))
    if route is None:
        if target in KNOWN_PATHS:
            raise HttpError(405, "method not allowed")
        raise HttpError(404, "not found")
    return route


CORE_ROUTES = {
    ("POST", "/relay/cmd"): "cmd",
    ("POST", "/relay/upload"): "upload",
    ("POST", "/relay/desktop"): "desktop",
    ("GET", "/pty"): "pty",
    ("GET", "/relay"): "relay",
    ("GET", "/vnc"): "vnc",
    ("POST", "/egress/cut"): "cut",
}


def preview_route(method: str, target: str) -> str:
    """A `/preview/<port>/...` target: the port in the pool, the path free of the
    traversal tricks `_check_target` refuses; a query is allowed (dev servers use
    one)."""
    match = _PREVIEW_TARGET.fullmatch(target)
    if match is None or _BAD_VALUE_CHARS.search(target) or " " in target:
        raise HttpError(400, "bad preview target")
    path = match.group(2) or "/"
    lowered = path.lower()
    if "\\" in target or any(enc in lowered for enc in ("%2e", "%2f", "%5c")):
        raise HttpError(400, "encoded path characters refused")
    if any(seg in (".", "..") for seg in path.split("/")):
        raise HttpError(400, "dot segments refused")
    if int(match.group(1)) not in PREVIEW_PORTS:
        raise HttpError(404, "not found")
    if method not in ("GET", "HEAD", "POST"):
        raise HttpError(405, "method not allowed")
    return "preview"


def core_route(method: str, target: str) -> str:
    """The coder_core allowlist."""
    if target.startswith("/preview/"):
        return preview_route(method, target)
    _check_target(target)
    route = CORE_ROUTES.get((method, target))
    if route is None:
        if target in {path for _, path in CORE_ROUTES}:
            raise HttpError(405, "method not allowed")
        raise HttpError(404, "not found")
    return route


def forward_headers(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [
        (name, value)
        for name, value in headers
        if name.lower() not in DROP_HEADERS
        and not name.lower().startswith(DROP_PREFIXES)
    ]


def core_forward_headers(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [
        (name, value)
        for name, value in headers
        if name.lower() not in CORE_DROP_HEADERS
        and not name.lower().startswith(CORE_DROP_PREFIXES)
    ]


def relay_secret_ok(headers: list[tuple[str, str]], secret: str) -> bool:
    """Exactly one X-Coder-Relay, equal to the secret, compared in constant time."""
    values = _header_values(headers, RELAY_HEADER)
    if len(values) != 1:
        return False
    return hmac.compare_digest(values[0].encode("latin-1"), secret.encode())


def ws_accept(key: str) -> str:
    digest = hashlib.sha1((key + _WS_GUID).encode(), usedforsecurity=False).digest()
    return base64.b64encode(digest).decode()


def _header_values(headers: list[tuple[str, str]], name: str) -> list[str]:
    return [value for key, value in headers if key.lower() == name]


def hold_reason(head: bytes) -> str | None:
    """None unless the api's response head is a 503; then its X-Coder-Hold reason, or ""
    for an unmarked 503 (held for less long)."""
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) < 2 or parts[1] != "503":
        return None
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name.strip().lower() == "x-coder-hold":
            reason = value.strip().lower()
            return reason if reason in HOLD_REASONS else ""
    return ""


# A completion over the body cap is a history grown too large (a desktop session's
# screenshots, C6b): answered as a context overflow so OpenCode compacts it, rather than
# a 413 it would resend unchanged on every later call.
OVERFLOW_DETAIL = "the conversation is over the size this session sends; compact it"


def error_response(status: int, detail: str, *, overflow: bool = False) -> bytes:
    if overflow:
        error = {
            "message": detail,
            "type": "invalid_request_error",
            "code": "context_length_exceeded",
        }
        body = json.dumps({"error": error}).encode()
    else:
        body = ('{"detail":"' + detail + '"}').encode()
    head = (
        f"HTTP/1.1 {status} {REASONS[status]}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    )
    return head.encode() + body


class Lane:
    """One request in flight, a few waiting, the rest refused with 429."""

    def __init__(self, in_flight: int, waiting: int) -> None:
        self._sem = asyncio.Semaphore(in_flight)
        self._cap = in_flight + waiting
        self.count = 0

    @contextlib.contextmanager
    def reserve(self) -> Iterator[None]:
        # Taken before the body is read, so a refused request never costs its body's
        # memory: at most `cap` bodies per lane are ever held.
        if self.count >= self._cap:
            raise HttpError(429, "session queue full")
        self.count += 1
        try:
            yield
        finally:
            self.count -= 1

    @property
    def sem(self) -> asyncio.Semaphore:
        return self._sem


class Throttle:
    """A token bucket that lets callers run into debt and sleep it off.

    Shared by concurrent pipes on one event loop: each caller charges its bytes and
    waits out the deficit, so the total rate holds however many connections share it.
    """

    def __init__(self, rate: int, burst: int) -> None:
        self._rate = rate
        self._burst = burst
        self._tokens = float(burst)
        self._stamp = -1.0

    async def take(self, n: int) -> None:
        now = asyncio.get_running_loop().time()
        if self._stamp >= 0:
            refill = (now - self._stamp) * self._rate
            self._tokens = min(float(self._burst), self._tokens + refill)
        self._stamp = now
        self._tokens -= n
        if self._tokens < 0:
            await asyncio.sleep(-self._tokens / self._rate)


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()


class Gateway:
    def __init__(self, config: Config, limits: Limits | None = None) -> None:
        self.config = config
        self.limits = limits or Limits()
        lim = self.limits
        llm_waiting = lim.desktop_llm_waiting if config.desktop else lim.waiting
        self.llm_body = lim.desktop_llm_body if config.desktop else lim.llm_body
        self.lanes = {
            "llm": Lane(lim.in_flight, llm_waiting),
            "mcp": Lane(lim.in_flight, lim.waiting),
            "mcp_stream": Lane(lim.stream_in_flight, 0),
        }
        self.http_conns = 0
        self.proxy_conns = 0
        # The tasks serving open :3128 connections, so a cut can end every one.
        self._proxy_tasks: set[asyncio.Task[None]] = set()
        self._cut_tasks: set[asyncio.Task[None]] = set()
        self.cut_hold_s = CUT_HOLD_S
        self._proxy_hold_until = 0.0
        self.upload = Throttle(lim.upload_rate, lim.upload_burst)
        self.core_conns = 0
        self.pty_sockets = 0
        self.pty_in = Throttle(lim.pty_rate, lim.pty_burst)
        self.pty_out = Throttle(lim.pty_rate, lim.pty_burst)
        self.relay_sockets = 0
        self.relay_in = Throttle(lim.relay_rate, lim.relay_burst)
        self.relay_out = Throttle(lim.relay_rate, lim.relay_burst)
        self.relay_frames_in = Throttle(lim.relay_frame_rate, lim.relay_frame_burst)
        self.relay_frames_out = Throttle(lim.relay_frame_rate, lim.relay_frame_burst)
        self.vnc_sockets = 0
        self.vnc_in = Throttle(lim.vnc_rate_in, lim.vnc_burst_in)
        self.vnc_out = Throttle(lim.vnc_rate_out, lim.vnc_burst_out)
        self.vnc_frames_in = Throttle(lim.vnc_frame_rate, lim.vnc_frame_burst)
        self.vnc_frames_out = Throttle(lim.vnc_frame_rate, lim.vnc_frame_burst)
        self.holds = 0
        self._servers: list[asyncio.Server] = []
        self._core: asyncio.Server | None = None

    async def start(
        self,
        http_port: int | None = None,
        proxy_port: int | None = None,
        core_port: int | None = None,
    ) -> None:
        ip = self.config.listen_ip
        lim = self.limits.head_bytes
        http = await asyncio.start_server(
            self._serve_http,
            ip,
            HTTP_PORT if http_port is None else http_port,
            limit=lim,
        )
        proxy = await asyncio.start_server(
            self._serve_proxy,
            ip,
            PROXY_PORT if proxy_port is None else proxy_port,
            limit=lim,
        )
        self._servers = [http, proxy]
        if self.config.core_ip is not None:
            self._core = await asyncio.start_server(
                self._serve_core,
                self.config.core_ip,
                CORE_PORT if core_port is None else core_port,
                limit=lim,
            )

    @property
    def ports(self) -> tuple[int, int]:
        http, proxy = self._servers[:2]
        return http.sockets[0].getsockname()[1], proxy.sockets[0].getsockname()[1]

    @property
    def core_port(self) -> int | None:
        if self._core is None:
            return None
        return self._core.sockets[0].getsockname()[1]

    async def close(self) -> None:
        servers = [*self._servers, *([self._core] if self._core else [])]
        for server in servers:
            server.close()
            await server.wait_closed()

    # --- :8080 --------------------------------------------------------------------

    async def _serve_http(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if self.http_conns >= self.limits.http_conns:
            await _close(writer)
            return
        self.http_conns += 1
        try:
            await self._exchange(reader, writer)
        except HttpError as exc:
            log.info("refused %d %s", exc.status, exc.detail)
            with contextlib.suppress(ConnectionError):
                writer.write(
                    error_response(exc.status, exc.detail, overflow=exc.overflow)
                )
                await writer.drain()
        except (_Cut, ConnectionError, asyncio.IncompleteReadError, TimeoutError):
            pass
        finally:
            self.http_conns -= 1
            await _close(writer)

    async def _read_head(self, reader: asyncio.StreamReader) -> Request:
        try:
            raw = await asyncio.wait_for(
                reader.readuntil(b"\r\n\r\n"), self.limits.head_timeout_s
            )
        except asyncio.LimitOverrunError as exc:
            raise HttpError(431, "request head too large") from exc
        except TimeoutError as exc:
            raise HttpError(408, "request head timeout") from exc
        return parse_head(raw, self.limits)

    async def _exchange(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        request = await self._read_head(reader)
        api_path, lane_name = route_for(request.method, request.target)
        cap = self.llm_body if lane_name == "llm" else self.limits.mcp_body
        expect = _header_values(request.headers, "expect")
        if expect and [v.lower() for v in expect] != ["100-continue"]:
            raise HttpError(417, "unsupported expectation")
        lane = self.lanes[lane_name]
        with lane.reserve():
            if expect:
                writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                await writer.drain()
            try:
                body = await self._read_body(reader, request, cap)
            except HttpError as exc:
                if exc.status != 413 or lane_name != "llm":
                    raise
                await self._discard(reader, request, cap)
                raise HttpError(400, OVERFLOW_DETAIL, overflow=True) from None
            log.info("%s %s (%d bytes)", request.method, request.target, len(body))
            watcher = asyncio.create_task(self._watch_client(reader))
            work = asyncio.create_task(
                self._admitted(lane, request, api_path, body, writer)
            )
            try:
                done, _ = await asyncio.wait(
                    {work, watcher}, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                # Whichever ends first ends the other: a sandbox that hangs up frees
                # its lane (and the api's stream) at once instead of when it ends.
                watcher.cancel()
                work.cancel()
                await asyncio.gather(watcher, work, return_exceptions=True)
            if work in done:
                work.result()

    async def _read_body(
        self, reader: asyncio.StreamReader, request: Request, cap: int
    ) -> bytes:
        lengths = _header_values(request.headers, "content-length")
        encodings = _header_values(request.headers, "transfer-encoding")
        if request.method in ("GET", "HEAD"):
            if encodings or any(v != "0" for v in lengths):
                raise HttpError(400, "GET carries no body")
            return b""
        if lengths and encodings:
            raise HttpError(400, "both Content-Length and Transfer-Encoding")
        try:
            if encodings:
                if [v.lower() for v in encodings] != ["chunked"]:
                    raise HttpError(400, "unsupported Transfer-Encoding")
                return await asyncio.wait_for(
                    self._read_chunked(reader, cap), self.limits.body_timeout_s
                )
            if not lengths:
                return b""
            if len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 12:
                raise HttpError(400, "bad Content-Length")
            length = int(lengths[0])
            if length > cap:
                raise HttpError(413, "body over the cap")
            return await asyncio.wait_for(
                reader.readexactly(length), self.limits.body_timeout_s
            )
        except TimeoutError as exc:
            raise HttpError(408, "body timeout") from exc

    async def _discard(
        self, reader: asyncio.StreamReader, request: Request, cap: int
    ) -> None:
        """Read and drop an over-cap body declared by its length (up to four caps, in
        the body timeout), so the client gets the answer instead of a reset while it is
        still sending. Never held: each chunk is dropped as it arrives."""
        lengths = _header_values(request.headers, "content-length")
        if len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 12:
            return
        left = int(lengths[0])
        if left > 4 * cap:
            return

        async def drop() -> None:
            nonlocal left
            while left > 0:
                chunk = await reader.read(min(left, self.limits.chunk))
                if not chunk:
                    return
                left -= len(chunk)

        with contextlib.suppress(TimeoutError, ConnectionError):
            await asyncio.wait_for(drop(), self.limits.body_timeout_s)

    async def _read_chunked(self, reader: asyncio.StreamReader, cap: int) -> bytes:
        body = bytearray()
        while True:
            try:
                line = await reader.readuntil(b"\r\n")
            except asyncio.LimitOverrunError as exc:
                raise HttpError(400, "bad chunk size line") from exc
            match = _CHUNK_SIZE_LINE.fullmatch(line)
            if match is None:
                raise HttpError(400, "bad chunk size line")
            size = int(match.group(1), 16)
            if size == 0:
                break
            if len(body) + size > cap:
                raise HttpError(413, "body over the cap")
            body += await reader.readexactly(size)
            if await reader.readexactly(2) != b"\r\n":
                raise HttpError(400, "bad chunk terminator")
        # Trailers are read and discarded, never forwarded.
        while True:
            try:
                line = await reader.readuntil(b"\r\n")
            except asyncio.LimitOverrunError as exc:
                raise HttpError(400, "bad trailer") from exc
            if line == b"\r\n":
                return bytes(body)

    async def _watch_client(self, reader: asyncio.StreamReader) -> None:
        # The request is complete; anything more is pipelining this gateway does not
        # serve. Returning means the sandbox hung up (or overran) and the work ends.
        seen = 0
        while seen <= self.limits.trailing_bytes:
            chunk = await reader.read(self.limits.chunk)
            if not chunk:
                return
            seen += len(chunk)

    async def _admitted(
        self,
        lane: Lane,
        request: Request,
        api_path: str,
        body: bytes,
        writer: asyncio.StreamWriter,
    ) -> None:
        async with lane.sem:
            hold = lane is self.lanes["llm"]
            await self._forward(request, api_path, body, writer, hold=hold)

    def _upstream_head(self, request: Request, api_path: str, body: bytes) -> bytes:
        cfg = self.config
        lines = [
            f"{request.method} {api_path} HTTP/1.1",
            f"Host: {cfg.api_host}:{cfg.api_port}",
            f"Authorization: Bearer {cfg.model_token}",
            "Connection: close",
        ]
        lines += [
            f"{name}: {value}" for name, value in forward_headers(request.headers)
        ]
        if request.method == "POST":
            lines.append(f"Content-Length: {len(body)}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

    async def _forward(
        self,
        request: Request,
        api_path: str,
        body: bytes,
        writer: asyncio.StreamWriter,
        *,
        hold: bool = False,
    ) -> None:
        """Send the request to the api and relay its answer; on the `/llm` lane, a
        transient refusal (or no api at all) is retried instead, until its backstop."""
        cfg = self.config
        lim = self.limits
        loop = asyncio.get_running_loop()
        started = loop.time()
        while True:
            try:
                up_reader, up_writer = await asyncio.wait_for(
                    asyncio.open_connection(cfg.api_host, cfg.api_port),
                    lim.connect_timeout_s,
                )
            except (OSError, TimeoutError) as exc:
                if not hold or loop.time() - started >= lim.hold_backstop_s:
                    raise HttpError(502, "api unreachable") from exc
                await self._hold_wait("unreachable")
                continue
            try:
                up_writer.write(self._upstream_head(request, api_path, body))
                up_writer.write(body)
                await up_writer.drain()
                try:
                    head = await up_reader.readuntil(b"\r\n\r\n")
                except (asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
                    raise HttpError(502, "api closed without answering") from exc
                reason = hold_reason(head) if hold else None
                backstop = lim.hold_backstop_s if reason else lim.plain_hold_s
                if reason is None or loop.time() - started >= backstop:
                    await self._relay(up_reader, writer, prefix=head)
                    return
            finally:
                await _close(up_writer)
            await self._hold_wait(reason or "503")

    async def _hold_wait(self, reason: str) -> None:
        self.holds += 1
        log.info("holding a model call (%s)", reason)
        await asyncio.sleep(self.limits.hold_retry_s)

    async def _relay(
        self,
        upstream: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        prefix: bytes = b"",
    ) -> None:
        """Stream the api's raw response bytes to the sandbox, undecoded.

        Two halves decoupled by a capped queue: the pump reads the api at full speed, so
        the api's stream (and any box-wide lock it holds) ends when the api is done, not
        when the sandbox has read it; the sender must keep up a minimum read rate and
        finish soon after the api has.
        """
        lim = self.limits
        loop = asyncio.get_running_loop()
        pending: deque[bytes] = deque([prefix] if prefix else [])
        ready = asyncio.Event()
        state = {"done_at": -1.0, "total": len(prefix), "overflow": False}

        async def pump() -> None:
            try:
                while chunk := await upstream.read(lim.chunk):
                    state["total"] += len(chunk)
                    if state["total"] > lim.response_cap:
                        state["overflow"] = True
                        break
                    pending.append(chunk)
                    ready.set()
            except ConnectionError:
                pass
            finally:
                state["done_at"] = loop.time()
                ready.set()

        sock = writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, lim.send_buffer)
        writer.transport.set_write_buffer_limits(high=0)
        pump_task = asyncio.create_task(pump())
        sent = 0
        try:
            while True:
                if state["overflow"]:
                    raise _Cut("response over the cap")
                if pending:
                    chunk = pending.popleft()
                    timeout = len(chunk) / lim.min_read_rate + lim.read_grace_s
                    if state["done_at"] >= 0:
                        left = (
                            state["done_at"] + lim.finish_after_upstream_s - loop.time()
                        )
                        timeout = min(timeout, left)
                    writer.write(chunk)
                    sent += len(chunk)
                    try:
                        await asyncio.wait_for(writer.drain(), max(timeout, 0.0))
                    except TimeoutError as exc:
                        raise _Cut("sandbox read too slowly") from exc
                    continue
                if state["done_at"] >= 0:
                    break
                ready.clear()
                await ready.wait()
            if sent == 0:
                raise HttpError(502, "api closed without answering")
        finally:
            pump_task.cancel()
            await asyncio.gather(pump_task, return_exceptions=True)

    # --- coder_core :8090 ------------------------------------------------------------

    async def _serve_core(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if self.core_conns >= self.limits.core_conns:
            await _close(writer)
            return
        self.core_conns += 1
        try:
            await self._core_exchange(reader, writer)
        except HttpError as exc:
            log.info("core refused %d %s", exc.status, exc.detail)
            with contextlib.suppress(ConnectionError):
                writer.write(error_response(exc.status, exc.detail))
                await writer.drain()
        except (_Cut, ConnectionError, asyncio.IncompleteReadError, TimeoutError):
            pass
        finally:
            self.core_conns -= 1
            await _close(writer)

    async def _core_exchange(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        request = await self._read_head(reader)
        # Before routing: without the secret nothing, not even a 404, says what is here.
        if not relay_secret_ok(request.headers, self.config.relay_secret or ""):
            raise HttpError(401, "relay secret missing or wrong")
        route = core_route(request.method, request.target)
        if route in ("vnc", "desktop") and not self.config.desktop:
            raise HttpError(404, "not found")
        if route == "cmd":
            body = await self._read_body(reader, request, self.limits.cmd_body)
            await self._relay_cmd(request, body, writer, "/cmd")
        elif route == "upload":
            body = await self._read_body(reader, request, self.limits.upload_body)
            await self._relay_cmd(request, body, writer, "/upload")
        elif route == "desktop":
            body = await self._read_body(reader, request, self.limits.cmd_body)
            await self._relay_cmd(request, body, writer, "/desktop")
        elif route == "preview":
            body = await self._read_body(reader, request, self.limits.preview_body)
            await self._preview(request, body, writer)
        elif route == "cut":
            cut = self.cut_proxy()
            body = f'{{"cut": {cut}}}'.encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        else:
            await self._websocket(reader, request, writer, route)

    def cut_proxy(self) -> int:
        """End every open :3128 connection and hold new ones off for `cut_hold_s`; how
        many were ended. After the hold, new ones meet coder-egress's current lists."""
        self._proxy_hold_until = asyncio.get_running_loop().time() + self.cut_hold_s
        tasks = list(self._proxy_tasks)
        for task in tasks:
            self._cut_tasks.add(task)
            task.cancel()
        log.info("cut %d proxy connections", len(tasks))
        return len(tasks)

    async def _open_relay(
        self,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        cfg = self.config
        try:
            return await asyncio.wait_for(
                asyncio.open_connection(
                    cfg.sandbox_ip, cfg.relay_port, limit=self.limits.head_bytes
                ),
                self.limits.connect_timeout_s,
            )
        except (OSError, TimeoutError) as exc:
            raise HttpError(502, "relay unreachable") from exc

    def _relay_head(self, request: Request, path: str, extra: list[str]) -> bytes:
        cfg = self.config
        lines = [
            f"{request.method} {path} HTTP/1.1",
            f"Host: {cfg.sandbox_ip}:{cfg.relay_port}",
            *extra,
        ]
        lines += [
            f"{name}: {value}" for name, value in core_forward_headers(request.headers)
        ]
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

    async def _preview(
        self, request: Request, body: bytes, writer: asyncio.StreamWriter
    ) -> None:
        up_reader, up_writer = await self._open_relay()
        try:
            extra = ["Connection: close"]
            if request.method == "POST":
                extra.append(f"Content-Length: {len(body)}")
            up_writer.write(self._relay_head(request, request.target, extra))
            up_writer.write(body)
            await up_writer.drain()
            await self._relay(up_reader, writer)
        finally:
            await _close(up_writer)

    async def _relay_cmd(
        self, request: Request, body: bytes, writer: asyncio.StreamWriter, path: str
    ) -> None:
        up_reader, up_writer = await self._open_relay()
        try:
            extra = ["Connection: close", f"Content-Length: {len(body)}"]
            up_writer.write(self._relay_head(request, path, extra))
            up_writer.write(body)
            await up_writer.drain()
            await self._relay(up_reader, writer)
        finally:
            await _close(up_writer)

    async def _websocket(
        self,
        reader: asyncio.StreamReader,
        request: Request,
        writer: asyncio.StreamWriter,
        route: str,
    ) -> None:
        upgrade = [v.lower() for v in _header_values(request.headers, "upgrade")]
        keys = _header_values(request.headers, "sec-websocket-key")
        versions = _header_values(request.headers, "sec-websocket-version")
        if (
            upgrade != ["websocket"]
            or len(keys) != 1
            or not _WS_KEY.fullmatch(keys[0])
            or versions != ["13"]
        ):
            raise HttpError(400, "not a websocket upgrade")
        lim = self.limits
        if route == "pty":
            if self.pty_sockets >= lim.pty_sockets:
                raise HttpError(429, "too many pty sockets")
            self.pty_sockets += 1
            try:
                await self._ws_session(
                    reader,
                    request,
                    keys[0],
                    writer,
                    "/pty",
                    lim.pty_frame,
                    (self.pty_in, None),
                    (self.pty_out, None),
                )
            finally:
                self.pty_sockets -= 1
            return
        if route == "vnc":
            if self.vnc_sockets >= lim.vnc_sockets:
                raise HttpError(429, "too many vnc sockets")
            self.vnc_sockets += 1
            try:
                await self._ws_session(
                    reader,
                    request,
                    keys[0],
                    writer,
                    "/vnc",
                    lim.vnc_frame,
                    (self.vnc_in, self.vnc_frames_in),
                    (self.vnc_out, self.vnc_frames_out),
                )
            finally:
                self.vnc_sockets -= 1
            return
        if self.relay_sockets >= lim.relay_sockets:
            raise HttpError(429, "too many relay sockets")
        self.relay_sockets += 1
        try:
            await self._ws_session(
                reader,
                request,
                keys[0],
                writer,
                "/relay",
                lim.relay_frame,
                (self.relay_in, self.relay_frames_in),
                (self.relay_out, self.relay_frames_out),
            )
        finally:
            self.relay_sockets -= 1

    async def _ws_session(
        self,
        reader: asyncio.StreamReader,
        request: Request,
        key: str,
        writer: asyncio.StreamWriter,
        path: str,
        frame_cap: int,
        inbound: tuple[Throttle, Throttle | None],
        outbound: tuple[Throttle, Throttle | None],
    ) -> None:
        up_reader, up_writer = await self._open_relay()
        try:
            # No extensions are offered upstream or accepted downstream: a compressed
            # frame under the cap could inflate past it.
            extra = [
                "Upgrade: websocket",
                "Connection: Upgrade",
                f"Sec-WebSocket-Key: {key}",
                "Sec-WebSocket-Version: 13",
            ]
            up_writer.write(self._relay_head(request, path, extra))
            await up_writer.drain()
            try:
                head = await asyncio.wait_for(
                    up_reader.readuntil(b"\r\n\r\n"), self.limits.head_timeout_s
                )
            except (asyncio.LimitOverrunError, asyncio.IncompleteReadError) as exc:
                raise HttpError(502, "relay refused the upgrade") from exc
            except TimeoutError as exc:
                raise HttpError(502, "relay did not answer the upgrade") from exc
            if not head.startswith(b"HTTP/1.1 101 "):
                raise HttpError(502, "relay refused the upgrade")
            # The sandbox's head is never passed on: the api gets a clean one.
            writer.write(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {ws_accept(key)}\r\n\r\n"
                ).encode()
            )
            await writer.drain()
            tasks = {
                asyncio.create_task(
                    self._ws_pipe(reader, up_writer, inbound[0], frame_cap, inbound[1])
                ),
                asyncio.create_task(
                    self._ws_pipe(
                        up_reader, writer, outbound[0], frame_cap, outbound[1]
                    )
                ),
            }
            # Either side ending, cleanly or not, ends the socket.
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()
        finally:
            await _close(up_writer)

    async def _ws_pipe(
        self,
        src: asyncio.StreamReader,
        dst: asyncio.StreamWriter,
        throttle: Throttle,
        frame_cap: int,
        frames: Throttle | None = None,
    ) -> None:
        """Copy WebSocket frames unchanged, refusing any whose payload passes the
        frame cap before a byte of it is copied, and charging every byte (and, where
        given, every frame) to the session's rate."""
        lim = self.limits
        while True:
            try:
                head = await src.readexactly(2)
            except asyncio.IncompleteReadError:
                return
            size = head[1] & 0x7F
            ext = b""
            if size == 126:
                ext = await src.readexactly(2)
            elif size == 127:
                ext = await src.readexactly(8)
            if ext:
                size = int.from_bytes(ext, "big")
            mask = await src.readexactly(4) if head[1] & 0x80 else b""
            if size > frame_cap:
                raise _Cut("websocket frame over the cap")
            if frames is not None:
                await frames.take(1)
            await throttle.take(len(head) + len(ext) + len(mask) + size)
            dst.write(head + ext + mask)
            left = size
            while left:
                chunk = await src.readexactly(min(left, lim.chunk))
                left -= len(chunk)
                dst.write(chunk)
                await dst.drain()
            await dst.drain()

    # --- :3128 --------------------------------------------------------------------

    async def _serve_proxy(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if asyncio.get_running_loop().time() < self._proxy_hold_until:
            with contextlib.suppress(ConnectionError):
                writer.write(error_response(503, "egress is being narrowed"))
                await writer.drain()
            await _close(writer)
            return
        if self.proxy_conns >= self.limits.proxy_conns:
            with contextlib.suppress(ConnectionError):
                writer.write(error_response(503, "proxy connection cap"))
                await writer.drain()
            await _close(writer)
            return
        self.proxy_conns += 1
        task = asyncio.current_task()
        assert task is not None
        self._proxy_tasks.add(task)
        try:
            await self._proxy(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError, TimeoutError):
            pass
        except asyncio.CancelledError:
            # A cut ends this connection and nothing else; any other cancel goes on.
            if task not in self._cut_tasks:
                raise
            task.uncancel()
        finally:
            self._proxy_tasks.discard(task)
            self._cut_tasks.discard(task)
            self.proxy_conns -= 1
            await _close(writer)

    async def _proxy(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        lim = self.limits
        try:
            line = await asyncio.wait_for(reader.readuntil(b"\n"), lim.head_timeout_s)
        except asyncio.LimitOverrunError:
            line = b""
        # Only the request line is looked at, and only to refuse what is not a proxy
        # request; Squid sees the sandbox's bytes unchanged, and Squid is the policy.
        if not _PROXY_LINE.fullmatch(line):
            writer.write(error_response(400, "not a proxy request"))
            await writer.drain()
            return
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(
                    self.config.egress_host, self.config.egress_port
                ),
                lim.connect_timeout_s,
            )
        except (OSError, TimeoutError):
            writer.write(error_response(502, "egress unreachable"))
            await writer.drain()
            return
        try:
            await self.upload.take(len(line))
            up_writer.write(line)
            tasks = {
                asyncio.create_task(self._pipe(reader, up_writer, self.upload)),
                asyncio.create_task(self._pipe(up_reader, writer)),
            }
            # Half-close is passed on, so one direction ending is not the end; an
            # error in either is. A cut (this task canceled) ends both pipes too.
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            for task in done:
                task.result()
        finally:
            await _close(up_writer)

    async def _pipe(
        self,
        src: asyncio.StreamReader,
        dst: asyncio.StreamWriter,
        throttle: Throttle | None = None,
    ) -> None:
        while chunk := await src.read(self.limits.chunk):
            if throttle is not None:
                await throttle.take(len(chunk))
            dst.write(chunk)
            await dst.drain()
        if dst.can_write_eof():
            dst.write_eof()


async def run(config: Config, stop: asyncio.Event | None = None) -> None:
    gateway = Gateway(config)
    await gateway.start()
    log.info(
        "coder gateway for %s on %s (coder_core %s)",
        config.sid,
        config.listen_ip,
        config.core_ip,
    )
    stop = stop or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    await gateway.close()


def main(env: Mapping[str, str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr
    )
    try:
        config = load_config(os.environ if env is None else env)
    except ConfigError as exc:
        log.error("refusing to start: %s", exc)
        return 2
    asyncio.run(run(config))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
