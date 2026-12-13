"""The Coder image re-encode (CODER_SESSIONS_PLAN C6b, and "Attachments").

A session's images reach the model (a desktop session's screenshots, the images the
owner attaches), and they are hostile bytes: the sandbox can hand OpenCode any PNG it
likes. llama-server's image decoder sits on `internal` beside the database, so it must
never see them. One fixed command,
`coder.reencode`, decodes a PNG in a throwaway gVisor container (no network, no
capabilities, one core, 512 MB, in the coder slice, killed at 30 s) with the session
image's own stdlib decoder, which prints only the pixels. Those are checked for the
exact size the header promised and written into a PNG built here, from nothing but the
width, the height and the RGB bytes, so what llama-server decodes is always a file this
module wrote.

The PNG goes into the container through `put_archive` before it starts (so nothing from
a request reaches the container's argv or environment), which needs a writable root;
the container is gone a moment later, and there is nothing in it worth keeping.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import io
import re
import struct
import tarfile
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, cast

from docker.errors import ImageNotFound
from docker.types import LogConfig

from supervisor.gateway import CODER_IMAGE, CODER_SLICE

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable

    import docker

# Through the system python, isolated (-I): no PATH lookup, no user site-packages, so
# nothing under the image's /home/coder can ever stand in for the decoder.
REENCODE_ENTRYPOINT = ["/usr/bin/python3", "-I", "/usr/local/bin/coder-png-decode"]
REENCODE_LABEL = "jbrain.coder.reencode"
IN_DIR = "/tmp"
IN_NAME = "in.png"
# The MCP server's own caps on what a screenshot may be; the decoder holds the same.
MAX_PNG_BYTES = 4 * 1024 * 1024
MAX_WIDTH = 1920
MAX_HEIGHT = 1200
TIMEOUT_S = 30.0
REENCODE_MEM = "512m"
# runsc's own Sentry and gofer threads count against the container's pids limit.
REENCODE_PIDS = 128
REENCODE_NANO_CPUS = 1_000_000_000
# Two at once: a session's history holds several screenshots, each re-encoded once (the
# api keeps the answer, refusals too), and more than two in flight is a sandbox pushing.
SLOTS = 2
SLOT_WAIT_S = 10.0
# The header line and the base64 of the largest screen, with room for newlines.
OUT_CAP = 64 + (MAX_WIDTH * MAX_HEIGHT * 3 + 2) // 3 * 4
STDERR_CAP = 4096
_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_HEADER_RE = re.compile(rb"([0-9]{1,4}) ([0-9]{1,4})")


class ReencodeRefusedError(ValueError):
    """Not a screenshot this path takes (422): the message says why."""


class ReencodeBusyError(RuntimeError):
    """Every slot is taken (503): the api holds the call and retries."""


class ReencodeUnavailableError(RuntimeError):
    """The session image is missing or docker failed (502): not held, since retrying
    the same call would only start and fail another container."""


@dataclass(frozen=True, slots=True)
class ReencodeRun:
    """What one decoder container left. `exit_code` is None when it was killed."""

    exit_code: int | None
    stdout: bytes
    truncated: bool
    stderr: str


class ReencodeDocker(Protocol):
    def run(self, png: bytes, timeout_s: float) -> ReencodeRun: ...

    def remove_leftovers(self) -> int: ...


def _tar(png: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        info = tarfile.TarInfo(IN_NAME)
        info.size = len(png)
        info.mode = 0o444
        tar.addfile(info, io.BytesIO(png))
    return buffer.getvalue()


def _read_capped(chunks: Iterable[bytes], cap: int) -> tuple[bytes, bool]:
    """At most `cap` bytes of a log stream, and whether it held more; a bytearray, since
    a full screen's pixels arrive as hundreds of small frames."""
    buffer = bytearray()
    truncated = False
    for chunk in chunks:
        buffer += chunk
        if len(buffer) > cap:
            del buffer[cap:]
            truncated = True
            break
    close = getattr(chunks, "close", None)
    if callable(close):
        with contextlib.suppress(Exception):
            close()
    return bytes(buffer), truncated


class ReencodeDockerOps:
    """The docker boundary: every value is a constant but the PNG, which only ever
    travels as a file in a tar the container reads."""

    def __init__(self, client: docker.DockerClient) -> None:
        self._client = client

    def run(self, png: bytes, timeout_s: float) -> ReencodeRun:
        try:
            container = self._client.containers.create(
                CODER_IMAGE,
                entrypoint=REENCODE_ENTRYPOINT,
                command=[f"{IN_DIR}/{IN_NAME}"],
                name=f"jbrain-coder-reencode-{uuid.uuid4().hex}",
                labels={REENCODE_LABEL: "1"},
                runtime="runsc",
                network_mode="none",
                user="coder",
                cgroup_parent=CODER_SLICE,
                mem_limit=REENCODE_MEM,
                memswap_limit=REENCODE_MEM,
                pids_limit=REENCODE_PIDS,
                nano_cpus=REENCODE_NANO_CPUS,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                log_config=LogConfig(
                    type=LogConfig.types.JSON, config={"max-size": "32m"}
                ),
            )
        except ImageNotFound:
            raise ReencodeUnavailableError(
                f"{CODER_IMAGE} is not built; run Ops → Update"
            ) from None
        except Exception as exc:
            raise ReencodeUnavailableError(
                f"could not create the decoder ({type(exc).__name__})"
            ) from None
        try:
            try:
                container.put_archive(IN_DIR, _tar(png))
                container.start()
            except Exception as exc:
                raise ReencodeUnavailableError(
                    f"could not start the decoder ({type(exc).__name__})"
                ) from None
            exit_code: int | None
            try:
                result = cast("dict[str, Any]", container.wait(timeout=timeout_s))
                exit_code = int(result.get("StatusCode", -1))
            except Exception:
                exit_code = None
                with contextlib.suppress(Exception):
                    container.kill()
            try:
                out, truncated = _read_capped(
                    container.logs(
                        stdout=True, stderr=False, stream=True, follow=False
                    ),
                    OUT_CAP,
                )
                err, _ = _read_capped(
                    container.logs(
                        stdout=False, stderr=True, stream=True, follow=False
                    ),
                    STDERR_CAP,
                )
            except Exception as exc:
                raise ReencodeUnavailableError(
                    f"could not read the decoder ({type(exc).__name__})"
                ) from None
            return ReencodeRun(
                exit_code, out, truncated, err.decode("utf-8", errors="replace")
            )
        finally:
            with contextlib.suppress(Exception):
                container.remove(force=True)

    def remove_leftovers(self) -> int:
        """Decoders a supervisor restart left behind; only this label is touched."""
        removed = 0
        for stale in self._client.containers.list(
            all=True, filters={"label": REENCODE_LABEL}
        ):
            with contextlib.suppress(Exception):
                stale.remove(force=True)
                removed += 1
        return removed


def png_header(data: bytes) -> tuple[int, int]:
    """The width and height a PNG's IHDR claims, read at fixed offsets (nothing is
    decoded here). Refuses what the decoder would refuse anyway, without a container."""
    if len(data) > MAX_PNG_BYTES:
        raise ReencodeRefusedError(f"screenshot over {MAX_PNG_BYTES} bytes")
    if len(data) < 33 or not data.startswith(_SIGNATURE) or data[12:16] != b"IHDR":
        raise ReencodeRefusedError("not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    if not (0 < width <= MAX_WIDTH and 0 < height <= MAX_HEIGHT):
        raise ReencodeRefusedError(
            f"screenshot is {width}x{height}, over {MAX_WIDTH}x{MAX_HEIGHT}"
        )
    return width, height


def parse_output(stdout: bytes, width: int, height: int) -> bytes:
    """The decoder's RGB, only when it is exactly the size the header promised."""
    head, _, body = stdout.partition(b"\n")
    match = _HEADER_RE.fullmatch(head)
    if match is None or (int(match.group(1)), int(match.group(2))) != (width, height):
        raise ReencodeRefusedError("the decoder answered with the wrong size")
    try:
        rgb = base64.b64decode(body.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ReencodeRefusedError("the decoder's pixels are not base64") from None
    if len(rgb) != width * height * 3:
        raise ReencodeRefusedError("the decoder's pixels are the wrong length")
    return rgb


def _chunk(kind: bytes, body: bytes) -> bytes:
    return (
        struct.pack(">I", len(body))
        + kind
        + body
        + struct.pack(">I", zlib.crc32(kind + body))
    )


def encode_png(width: int, height: int, rgb: bytes) -> bytes:
    """An 8-bit RGB PNG of `rgb`, rows unfiltered: the only file llama-server sees."""
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride : (y + 1) * stride] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        _SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw, 6))
        + _chunk(b"IEND", b"")
    )


class CoderReencoder:
    """`await reencode(png) -> png`, at most SLOTS at once. The slots are taken on the
    event loop before the body is read, and the runs go to a pool of their own, so a
    sandbox pushing screenshots can neither hold the shared thread pool's workers in
    a wait nor queue more than SLOTS bodies in memory."""

    def __init__(
        self, docker: ReencodeDocker, *, slots: int = SLOTS, wait_s: float = SLOT_WAIT_S
    ) -> None:
        self._docker = docker
        self._slots = asyncio.Semaphore(slots)
        self._pool = ThreadPoolExecutor(
            max_workers=slots, thread_name_prefix="reencode"
        )
        self._wait_s = wait_s

    def cleanup_leftovers(self) -> int:
        return self._docker.remove_leftovers()

    @contextlib.asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """One decoder slot, or ReencodeBusyError after the wait."""
        try:
            await asyncio.wait_for(self._slots.acquire(), self._wait_s)
        except TimeoutError:
            raise ReencodeBusyError("every screenshot decoder is busy") from None
        try:
            yield
        finally:
            self._slots.release()

    async def reencode(self, png: bytes) -> bytes:
        """Run under `slot()`."""
        width, height = png_header(png)
        loop = asyncio.get_running_loop()
        run = await loop.run_in_executor(self._pool, self._docker.run, png, TIMEOUT_S)
        if run.exit_code is None:
            raise ReencodeRefusedError("the decoder ran past its time")
        if run.exit_code != 0:
            # Only the decoder's own one-line refusal is passed on; anything else (a
            # traceback, an OOM kill) is named by its exit code alone.
            first = run.stderr.strip().splitlines()[0] if run.stderr.strip() else ""
            if first.startswith("refused: "):
                raise ReencodeRefusedError(first.removeprefix("refused: ")[:200])
            raise ReencodeRefusedError(f"the decoder exited {run.exit_code}")
        if run.truncated:
            raise ReencodeRefusedError("the decoder answered with too much")
        return encode_png(width, height, parse_output(run.stdout, width, height))
