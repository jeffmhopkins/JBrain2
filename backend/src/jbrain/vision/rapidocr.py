"""Client for the on-box RapidOCR sidecar — deterministic CPU OCR (PP-OCR via ONNX).

Mirrors `jbrain.web.search.SearxngClient`: a pinned base URL from config (never
model-supplied) and a thin, injectable httpx transport so tests run with no network
(DEVELOPMENT.md "no network in tests"). POSTs raw image bytes to the sidecar's `/ocr` and
returns the transcription. The sidecar is image-only — a PDF is rasterized by the caller
(one image per page, via `jbrain.ingest.imageprep.pdf_page_images`), which keeps the
service a dumb, stateless OCR box. docs/plans/RAPIDOCR_PLAN.md.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from dataclasses import dataclass

import httpx
import structlog

log = structlog.get_logger()

# A cold sidecar lazy-loads its engine on the first call (~1-2s), so the read must not time
# out under that first-request warmup.
_TIMEOUT = httpx.Timeout(60.0)


class OcrServiceError(RuntimeError):
    """OCR could not be completed — the sidecar is unconfigured, unreachable, or returned a
    non-2xx / malformed body. Surfaced to callers (the pipeline, the jerv/sandbox tools) as
    a recoverable error, never a crash."""


@dataclass(frozen=True)
class OcrResult:
    """One image's transcription: the joined text, the mean per-line confidence, and the raw
    line rows (`{text, box, score}`) for callers that want structure."""

    text: str
    mean_score: float
    lines: tuple[dict[str, object], ...] = ()


class RapidOcrClient:
    """POST an image to a pinned RapidOCR sidecar. `transport` is injectable so tests run
    against a mock with no network."""

    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    async def ocr(self, data: bytes, media_type: str = "application/octet-stream") -> OcrResult:
        if not self._base_url:
            raise OcrServiceError("OCR is not configured on this instance")
        if not data:
            raise OcrServiceError("OCR needs a non-empty image")
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
                resp = await client.post(
                    f"{self._base_url}/ocr",
                    content=data,
                    headers={"Content-Type": media_type},
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPStatusError as exc:
            log.warning("rapidocr.failed", status=exc.response.status_code)
            raise OcrServiceError("the OCR service is unavailable right now") from exc
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("rapidocr.failed", error=repr(exc))
            raise OcrServiceError("the OCR service is unavailable right now") from exc
        if not isinstance(body, dict):
            raise OcrServiceError("the OCR service returned a malformed response")
        raw_lines = body.get("lines")
        return OcrResult(
            text=str(body.get("text") or "").strip(),
            mean_score=float(body.get("mean_score") or 0.0),
            lines=tuple(raw_lines) if isinstance(raw_lines, list) else (),
        )


@dataclass(frozen=True)
class FaceBox:
    """One detected face in ORIGINAL-image pixels, corners not extents."""

    x1: int
    y1: int
    x2: int
    y2: int
    score: float


class FaceDetectUnavailable(OcrServiceError):
    """The sidecar has no face model (or none is configured). Distinct from a general
    failure because the caller's right response is to fall back to model grounding AND
    say it fell back — never to silently return fewer faces."""


async def detect_faces(
    client: RapidOcrClient, data: bytes, *, min_score: float = 0.6
) -> tuple[FaceBox, ...]:
    """Deterministic face boxes via the sidecar's YuNet (AGENT_CANVAS_PLAN W5).

    Worth the extra hop because the alternative — asking a vision model to box every
    face — fails in one direction and fails quietly: it misses people in a crowd and
    reports no error. An empty tuple here is a real "no faces", not a shrug."""
    # Kept a module function rather than a method so the OCR client stays a single-purpose
    # object; the sidecar just happens to host both, because opencv is already in it.
    base = client._base_url  # noqa: SLF001 - same module, one pinned base URL
    if not base:
        raise FaceDetectUnavailable("face detection is not configured on this instance")
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=client._transport) as http:  # noqa: SLF001
            resp = await http.post(
                f"{base}/detect/faces",
                content=data,
                params={"min_score": min_score},
                headers={"Content-Type": "application/octet-stream"},
            )
            if resp.status_code == 400:
                raise FaceDetectUnavailable(_detail(resp))
            resp.raise_for_status()
            body = resp.json()
    except FaceDetectUnavailable:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("rapidocr.faces_failed", error=repr(exc))
        raise FaceDetectUnavailable("the face detector is unavailable right now") from exc
    rows = body.get("faces") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise FaceDetectUnavailable("the face detector returned a malformed response")
    out: list[FaceBox] = []
    for row in rows:
        box = row.get("box") if isinstance(row, dict) else None
        if not (isinstance(box, list) and len(box) == 4):
            continue
        try:
            x1, y1, x2, y2 = (int(v) for v in box)
        except (TypeError, ValueError):
            continue
        if x2 > x1 and y2 > y1:
            out.append(FaceBox(x1, y1, x2, y2, float(row.get("score") or 0.0)))
    return tuple(out)


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "face detection failed"
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        return body["error"]
    return "face detection failed"


class DepthUnavailable(OcrServiceError):
    """No depth map: the sidecar is unconfigured, lacks the model, or failed. The video build
    leaves the picture flat rather than failing the render."""


# A draft is checked, then rendered, then often re-rendered at full quality, each a fresh
# build of the same pictures; caching the maps by content spares the box repeat passes. A
# map is ~100 KB, so 48 of them stay well under the api's memory budget.
_DEPTH_CACHE: OrderedDict[str, bytes] = OrderedDict()
_DEPTH_CACHE_MAX = 48
# A cold sidecar loads the ~99 MB net first (a few seconds); far past that it is stuck.
_DEPTH_TIMEOUT = httpx.Timeout(30.0)


async def depth_map(client: RapidOcrClient, data: bytes) -> bytes:
    """A grayscale PNG depth map for one picture (nearer brighter), from the sidecar's
    Depth Anything V2 Small. Raises DepthUnavailable on any failure."""
    key = hashlib.sha256(data).hexdigest()
    if key in _DEPTH_CACHE:
        _DEPTH_CACHE.move_to_end(key)
        return _DEPTH_CACHE[key]
    base = client._base_url  # noqa: SLF001 - same module, one pinned base URL
    if not base:
        raise DepthUnavailable("depth is not configured on this instance")
    if not data:
        raise DepthUnavailable("depth needs a non-empty image")
    try:
        async with httpx.AsyncClient(
            timeout=_DEPTH_TIMEOUT,
            transport=client._transport,  # noqa: SLF001
        ) as http:
            resp = await http.post(
                f"{base}/depth",
                content=data,
                headers={"Content-Type": "application/octet-stream"},
            )
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("rapidocr.depth_failed", error=repr(exc))
        raise DepthUnavailable("the depth model is unavailable right now") from exc
    png = resp.content
    if not png.startswith(b"\x89PNG"):
        raise DepthUnavailable("the depth model returned something other than a PNG")
    _DEPTH_CACHE[key] = png
    while len(_DEPTH_CACHE) > _DEPTH_CACHE_MAX:
        _DEPTH_CACHE.popitem(last=False)
    return png


class FacePrintsUnavailable(OcrServiceError):
    """No face prints: the sidecar is unconfigured, lacks SFace or YuNet, or failed."""


class FacePictureUnreadable(FacePrintsUnavailable):
    """The sidecar is up but could not read this picture."""


@dataclass(frozen=True)
class FacePrint:
    """One face in a picture: its box and YuNet score, and SFace's unit-length 128 numbers."""

    box: tuple[int, int, int, int]
    score: float
    vector: tuple[float, ...]


FACE_DIM = 128
# A warm pass is ~20 ms a face; a cold one loads two nets first.
_PRINTS_TIMEOUT = httpx.Timeout(15.0)


async def face_prints(client: RapidOcrClient, data: bytes) -> tuple[FacePrint, ...]:
    """Every face's print in one picture, largest first (docs/plans/FACE_ID_PLAN.md). An empty
    tuple is a real "no face here"."""
    base = client._base_url  # noqa: SLF001 - same module, one pinned base URL
    if not base:
        raise FacePrintsUnavailable("face prints are not configured on this instance")
    try:
        async with httpx.AsyncClient(timeout=_PRINTS_TIMEOUT, transport=client._transport) as http:  # noqa: SLF001
            resp = await http.post(
                f"{base}/faces/prints",
                content=data,
                headers={"Content-Type": "application/octet-stream"},
            )
        if resp.status_code == 400 and "unavailable" not in _detail(resp):
            raise FacePictureUnreadable(_detail(resp))
        resp.raise_for_status()
        body = resp.json()
    except FacePictureUnreadable:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise FacePrintsUnavailable(f"face prints failed: {type(exc).__name__}") from None
    rows = body.get("faces") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise FacePrintsUnavailable("the face prints came back malformed")
    out: list[FacePrint] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        box, vec = row.get("box"), row.get("print")
        if not (isinstance(box, list) and len(box) == 4):
            continue
        if not (isinstance(vec, list) and len(vec) == FACE_DIM):
            continue
        try:
            x1, y1, x2, y2 = (int(v) for v in box)
            vector = tuple(float(v) for v in vec)
        except (TypeError, ValueError):
            continue
        out.append(FacePrint((x1, y1, x2, y2), float(row.get("score") or 0.0), vector))
    return tuple(out)
