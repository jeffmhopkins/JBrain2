"""Client for the on-box `videorender` sidecar: an HTML project in, an MP4 out.

Mirrors `jbrain.pysandbox.PySandboxClient`: a pinned base URL from config (never
model-supplied) and an injectable httpx transport so tests run with no network.

A project is `index.html` plus the files it references (pictures, audio), sent as one
tarball. The sidecar adds GSAP at `vendor/gsap.min.js` itself. It runs one render at a time
and answers 409 while busy; lint and snapshots run beside a render.

**What the sidecar may be sent.** Owner pictures and audio, because a video of them is the
point (docs/plans/HTML_VIDEO_PLAN.md). That is acceptable only because the container sits on
an `internal: true` network shared with the api alone, refuses loopback and link-local from
the page, and wipes every job. Callers must still never put an http(s) reference in a page:
the compiler would try to fetch it, and there is no reason for a page to need the internet.
"""

from __future__ import annotations

import base64
import io
import math
import re
import tarfile
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

import httpx

# Lint and snapshots answer in seconds; their sidecar ceilings are 120 s and 240 s.
_TIMEOUT = httpx.Timeout(30.0, read=260.0)
# A project's pictures and audio, as uploaded. Mirrors the sidecar's own cap.
MAX_PROJECT_BYTES = 1024 * 1024 * 1024
MAX_SNAPSHOTS = 8
QUALITIES = frozenset({"draft", "standard"})
# A draft renders at a third of the page's size each way, sides rounded to even; mirrors the
# sidecar's `draft_page` and the PWA's video card.
DRAFT_DIVISOR = 3
# The earlier render a span is spliced into travels in the project tarball under this name;
# mirrors the sidecar's own.
SPLICE_BASE = "_jb_base.mp4"


def draft_size(width: int, height: int) -> tuple[int, int]:
    # Half up, not Python's half-to-even round, to match the sidecar and the PWA.
    return (
        max(2, math.floor(width / DRAFT_DIVISOR / 2 + 0.5) * 2),
        max(2, math.floor(height / DRAFT_DIVISOR / 2 + 0.5) * 2),
    )


# An absolute http(s) URL anywhere, or a protocol-relative one in src/href/url().
_REMOTE = re.compile(
    r"""(?i)\bhttps?://[^\s"'()<>]+|(?:src|href)\s*=\s*["']?//[^\s"'>]+|url\(\s*["']?//[^)]+"""
)

_NAMESPACE = re.compile(r"(?i)https?://www\.w3\.org/")


class VideoRenderError(RuntimeError):
    """The sidecar is unconfigured, unreachable, busy, or refused the project. The message
    is fit to hand back to the caller as is."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class RenderJob:
    id: str
    state: str  # running | done | failed | cancelled
    stage: str
    done: int
    total: int
    error: str
    elapsed_s: float
    size_bytes: int | None
    # The render's own file, kept beside a lighter streaming `output` when the sidecar's
    # delivery pass re-encoded it. None when the output is the render's own file.
    source_bytes: int | None = None
    # Wall seconds in each of the sidecar's stages.
    timings: dict[str, float] = field(default_factory=dict)
    # A span job's rendered seconds once snapped to keyframes, whether they were spliced
    # into the earlier video, and why the page was rendered whole instead.
    span: tuple[float, float] | None = None
    spliced: bool = False
    span_note: str = ""


def remote_references(html: str) -> list[str]:
    """Every http(s) or protocol-relative reference in a page. A project is self-contained by
    rule; the sidecar has no route out, so a remote reference is a broken picture at best."""
    # SVG and XHTML namespace names are URLs that nothing ever fetches.
    return sorted({m for m in _REMOTE.findall(html) if not _NAMESPACE.match(m)})


def pack_project(files: dict[str, bytes]) -> bytes:
    """A tarball of `files` (relative path -> bytes). `index.html` is required."""
    if "index.html" not in files:
        raise VideoRenderError("a video project needs an index.html")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name in sorted(files):
            if name.startswith("/") or ".." in name.split("/"):
                raise VideoRenderError(f"project path {name!r} leaves the project")
            data = files[name]
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    packed = buf.getvalue()
    if len(packed) > MAX_PROJECT_BYTES:
        raise VideoRenderError("the project is over 1 GB")
    return packed


def _job(data: dict[str, object]) -> RenderJob:
    size = data.get("size_bytes")
    source = data.get("source_bytes") if data.get("has_source") else None
    timings = data.get("timings")
    span = data.get("span")
    return RenderJob(
        id=str(data["id"]),
        state=str(data["state"]),
        stage=str(data.get("stage", "")),
        done=int(str(data.get("done", 0))),
        total=int(str(data.get("total", 0))),
        error=str(data.get("error", "")),
        elapsed_s=float(str(data.get("elapsed_s", 0.0))),
        size_bytes=int(str(size)) if size is not None else None,
        source_bytes=int(str(source)) if source is not None else None,
        timings=(
            {str(k): float(str(v)) for k, v in timings.items()} if isinstance(timings, dict) else {}
        ),
        span=(
            (float(str(span[0])), float(str(span[1])))
            if isinstance(span, list) and len(span) == 2
            else None
        ),
        spliced=data.get("spliced") is True,
        span_note=str(data.get("span_note") or ""),
    )


class VideoRenderClient:
    def __init__(self, base_url: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self._base = base_url.rstrip("/")
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._base)

    def _client(self) -> httpx.AsyncClient:
        if not self._base:
            raise VideoRenderError("video rendering is not configured")
        return httpx.AsyncClient(base_url=self._base, timeout=_TIMEOUT, transport=self._transport)

    async def _call(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        try:
            async with self._client() as client:
                resp = await client.request(method, path, **kwargs)  # type: ignore[arg-type]
        except httpx.HTTPError as exc:
            raise VideoRenderError(f"the video renderer is unreachable: {exc}") from exc
        if resp.status_code >= 400:
            try:
                detail = str(resp.json().get("detail", resp.text))
            except ValueError:
                detail = resp.text
            raise VideoRenderError(detail[:500] or "video renderer error", status=resp.status_code)
        return resp

    async def health(self) -> dict[str, object]:
        return (await self._call("GET", "/healthz")).json()

    async def start(
        self,
        project: bytes,
        *,
        fps: int = 30,
        quality: str = "standard",
        workers: int | None = None,
        span: tuple[float, float] | None = None,
    ) -> RenderJob:
        """`span` renders only those seconds: spliced into the earlier render when the project
        carries one at SPLICE_BASE, else as a clip of its own."""
        if quality not in QUALITIES:
            raise VideoRenderError(f"quality must be one of {sorted(QUALITIES)}")
        params: dict[str, str | int | float] = {"fps": fps, "quality": quality}
        if workers is not None:
            params["workers"] = workers
        if span is not None:
            params["start_s"], params["end_s"] = span
        resp = await self._call(
            "POST",
            "/jobs",
            params=params,
            content=project,
            headers={"content-type": "application/x-tar"},
        )
        return _job(resp.json())

    async def status(self, job_id: str) -> RenderJob:
        return _job((await self._call("GET", f"/jobs/{job_id}")).json())

    async def output(self, job_id: str) -> bytes:
        return (await self._call("GET", f"/jobs/{job_id}/output")).content

    async def stream_output(self, job_id: str) -> AsyncGenerator[bytes, None]:
        """The MP4 in chunks, for passing a long video on without holding it in memory."""
        async for chunk in self._stream(f"/jobs/{job_id}/output"):
            yield chunk

    async def stream_source(self, job_id: str) -> AsyncGenerator[bytes, None]:
        """The render's own full-quality MP4, when `RenderJob.source_bytes` says one exists."""
        async for chunk in self._stream(f"/jobs/{job_id}/source"):
            yield chunk

    async def _stream(self, path: str) -> AsyncGenerator[bytes, None]:
        try:
            async with (
                self._client() as client,
                client.stream("GET", path) as resp,
            ):
                if resp.status_code >= 400:
                    await resp.aread()
                    raise VideoRenderError(resp.text[:500], status=resp.status_code)
                async for chunk in resp.aiter_bytes():
                    yield chunk
        except httpx.HTTPError as exc:
            raise VideoRenderError(f"the video renderer is unreachable: {exc}") from exc

    async def poster(self, job_id: str) -> bytes:
        return (await self._call("GET", f"/jobs/{job_id}/poster")).content

    async def delete(self, job_id: str) -> None:
        await self._call("DELETE", f"/jobs/{job_id}")

    async def lint(self, project: bytes) -> dict[str, object]:
        return (await self._call("POST", "/lint", content=project)).json()

    async def snapshots(
        self, project: bytes, at: list[float], *, spare: bool = False
    ) -> list[tuple[float, bytes]]:
        """Stills of the page at `at` seconds. `spare` asks only if a check slot stays free
        after it: the sidecar answers 409 otherwise."""
        if not 1 <= len(at) <= MAX_SNAPSHOTS:
            raise VideoRenderError(f"1 to {MAX_SNAPSHOTS} snapshot times")
        params = {"at": ",".join(f"{t:g}" for t in at)}
        if spare:
            params["spare"] = "1"
        resp = await self._call("POST", "/snapshots", params=params, content=project)
        stills = resp.json().get("stills", [])
        return [(float(s["t"]), base64.b64decode(s["png_base64"])) for s in stills]
