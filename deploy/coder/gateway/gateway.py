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

Only the sandbox side exists in C1; the coder_core listener (/relay, /pty, /preview)
comes in C2.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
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

_TOKEN_CHARS = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_BAD_VALUE_CHARS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_SID = re.compile(r"[a-z0-9]{11}")
_MODEL_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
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
    """A refusal answered before any response byte has gone to the sandbox."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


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


@dataclass(frozen=True)
class Limits:
    """Every cap and timeout; fixed in production, shrunk by the tests."""

    llm_body: int = 8 * 1024 * 1024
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
    return Config(sid, token, api_host, api_port, egress_host, egress_port, str(listen))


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


def route_for(method: str, target: str) -> tuple[str, str]:
    """Map an allowlisted (method, path) to (api path, lane); refuse everything else."""
    lowered = target.lower()
    if "\\" in target or any(enc in lowered for enc in ("%2e", "%2f", "%5c")):
        raise HttpError(400, "encoded path characters refused")
    if not target.startswith("/") or "?" in target or "#" in target:
        raise HttpError(400, "only an exact origin-form path is accepted")
    if any(seg in (".", "..") for seg in target.split("/")):
        raise HttpError(400, "dot segments refused")
    route = ROUTES.get((method, target))
    if route is None:
        if target in KNOWN_PATHS:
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


def _header_values(headers: list[tuple[str, str]], name: str) -> list[str]:
    return [value for key, value in headers if key.lower() == name]


def error_response(status: int, detail: str) -> bytes:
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
        self.lanes = {
            "llm": Lane(lim.in_flight, lim.waiting),
            "mcp": Lane(lim.in_flight, lim.waiting),
            "mcp_stream": Lane(lim.stream_in_flight, 0),
        }
        self.http_conns = 0
        self.proxy_conns = 0
        self.upload = Throttle(lim.upload_rate, lim.upload_burst)
        self._servers: list[asyncio.Server] = []

    async def start(
        self, http_port: int | None = None, proxy_port: int | None = None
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

    @property
    def ports(self) -> tuple[int, int]:
        http, proxy = self._servers
        return http.sockets[0].getsockname()[1], proxy.sockets[0].getsockname()[1]

    async def close(self) -> None:
        for server in self._servers:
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
                writer.write(error_response(exc.status, exc.detail))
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
        cap = self.limits.llm_body if lane_name == "llm" else self.limits.mcp_body
        expect = _header_values(request.headers, "expect")
        if expect and [v.lower() for v in expect] != ["100-continue"]:
            raise HttpError(417, "unsupported expectation")
        lane = self.lanes[lane_name]
        with lane.reserve():
            if expect:
                writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                await writer.drain()
            body = await self._read_body(reader, request, cap)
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
        if request.method == "GET":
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
            await self._forward(request, api_path, body, writer)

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
        self, request: Request, api_path: str, body: bytes, writer: asyncio.StreamWriter
    ) -> None:
        cfg = self.config
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(cfg.api_host, cfg.api_port),
                self.limits.connect_timeout_s,
            )
        except (OSError, TimeoutError) as exc:
            raise HttpError(502, "api unreachable") from exc
        try:
            up_writer.write(self._upstream_head(request, api_path, body))
            up_writer.write(body)
            await up_writer.drain()
            await self._relay(up_reader, writer)
        finally:
            await _close(up_writer)

    async def _relay(
        self, upstream: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Stream the api's raw response bytes to the sandbox, undecoded.

        Two halves decoupled by a capped queue: the pump reads the api at full speed, so
        the api's stream (and any box-wide lock it holds) ends when the api is done, not
        when the sandbox has read it; the sender must keep up a minimum read rate and
        finish soon after the api has.
        """
        lim = self.limits
        loop = asyncio.get_running_loop()
        pending: deque[bytes] = deque()
        ready = asyncio.Event()
        state = {"done_at": -1.0, "total": 0, "overflow": False}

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

    # --- :3128 --------------------------------------------------------------------

    async def _serve_proxy(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if self.proxy_conns >= self.limits.proxy_conns:
            with contextlib.suppress(ConnectionError):
                writer.write(error_response(503, "proxy connection cap"))
                await writer.drain()
            await _close(writer)
            return
        self.proxy_conns += 1
        try:
            await self._proxy(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError, TimeoutError):
            pass
        finally:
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
            # error in either is.
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_EXCEPTION
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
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
    log.info("coder gateway for %s on %s", config.sid, config.listen_ip)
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
