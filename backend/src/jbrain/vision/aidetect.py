"""Client for the on-box `aidetect` sidecar: open "was this made by AI?" detectors on the CPU.

Mirrors `RapidOcrClient`: a pinned base URL from config (never model-supplied) and an
injectable httpx transport so tests run with no network. The sidecar answers one shared
shape for every detector it hosts (deploy/aidetect/server.py): a verdict, each model's
probability and its own threshold call, and caveats.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import httpx
import structlog

log = structlog.get_logger()

# A check loads each model from disk, scores, and frees it (the sidecar keeps nothing
# resident), so a cold check is tens of seconds on a busy box, not the OCR's one or two.
_TIMEOUT = httpx.Timeout(180.0)

Verdict = Literal["likely_ai", "likely_not_ai", "uncertain"]
_VERDICTS: frozenset[str] = frozenset({"likely_ai", "likely_not_ai", "uncertain"})


class AiDetectError(RuntimeError):
    """The check could not be done: the sidecar is unconfigured, unreachable, or answered
    with an error or a malformed body. `user_message` is safe to show the owner; `refused`
    means the input itself was the problem (empty, too large, not an image), so a retry of
    the same bytes would fail the same way."""

    def __init__(
        self, message: str, *, user_message: str | None = None, refused: bool = False
    ) -> None:
        super().__init__(message)
        self.user_message = user_message or "The on-box AI detector isn't available right now."
        self.refused = refused


@dataclass(frozen=True)
class ModelScore:
    name: str
    probability: float
    flagged: bool


@dataclass(frozen=True)
class AiDetectResult:
    verdict: Verdict
    models: tuple[ModelScore, ...]
    caveats: tuple[str, ...] = ()


class AiDetectClient:
    """POST content to the pinned aidetect sidecar. `transport` is injectable for tests.

    Every request carries the box's free-RAM floor (the LLM evictor's live "Free-RAM
    headroom" setting, read per call, else `default_fraction`), and the sidecar loads a
    model only if its peak leaves that floor free. One floor for the whole box, so a check
    and an LLM load never disagree about how much room there is."""

    def __init__(
        self,
        base_url: str,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        default_fraction: float = 0.15,
        fraction_loader: Callable[[], Awaitable[float | None]] | None = None,
    ):
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._default_fraction = default_fraction
        self._fraction_loader = fraction_loader

    async def _free_fraction(self) -> float:
        if self._fraction_loader is not None:
            try:
                live = await self._fraction_loader()
            except Exception as exc:  # noqa: BLE001 - a settings read must not sink the check
                log.warning("aidetect.fraction_read_failed", error=repr(exc))
                live = None
            if live is not None:
                return live
        return self._default_fraction

    @property
    def configured(self) -> bool:
        return bool(self._base_url)

    async def detect_image(
        self, data: bytes, media_type: str = "application/octet-stream"
    ) -> AiDetectResult:
        if not self._base_url:
            raise AiDetectError("aidetect is not configured on this instance")
        if not data:
            raise AiDetectError("empty image", user_message="That image is empty.", refused=True)
        fraction = await self._free_fraction()
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
                resp = await client.post(
                    f"{self._base_url}/detect/image",
                    content=data,
                    headers={"Content-Type": media_type, "X-Free-Ram-Fraction": f"{fraction:g}"},
                )
        except httpx.HTTPError as exc:
            log.warning("aidetect.failed", error=repr(exc))
            raise AiDetectError("the aidetect sidecar is unreachable") from exc
        if resp.status_code in (400, 413):
            # The sidecar refused the bytes themselves; nothing on retry would change that.
            raise AiDetectError(
                f"aidetect refused the image ({resp.status_code})",
                user_message=(
                    "That file is too large to check."
                    if resp.status_code == 413
                    else "That file couldn't be read as an image."
                ),
                refused=True,
            )
        if resp.status_code == 503 and _reason(resp) == "memory":
            body = resp.json()
            free = float(body.get("available_bytes") or 0) / 1024**3
            raise AiDetectError(
                "aidetect skipped every model for memory",
                user_message=(
                    f"The box is short on memory right now ({free:.1f} GB free), so the AI"
                    " check didn't run, to keep the language models' room. Try again once"
                    " a model has unloaded."
                ),
            )
        if resp.status_code != 200:
            log.warning("aidetect.failed", status=resp.status_code)
            raise AiDetectError(f"aidetect answered {resp.status_code}")
        try:
            return _parse(resp.json())
        except (ValueError, TypeError, KeyError) as exc:
            raise AiDetectError("aidetect returned a malformed response") from exc


def _reason(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return ""
    return str(body.get("reason") or "") if isinstance(body, dict) else ""


def _parse(body: object) -> AiDetectResult:
    if not isinstance(body, dict):
        raise ValueError("body is not an object")
    verdict = body["verdict"]
    if verdict not in _VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    rows = body.get("models")
    if not isinstance(rows, list) or not rows:
        raise ValueError("no model scores")
    models = tuple(
        ModelScore(
            name=str(row["name"]),
            probability=min(1.0, max(0.0, float(row["probability"]))),
            flagged=bool(row["flagged"]),
        )
        for row in rows
    )
    caveats = body.get("caveats") or []
    if not isinstance(caveats, list):
        raise ValueError("caveats is not a list")
    return AiDetectResult(verdict=verdict, models=models, caveats=tuple(str(c) for c in caveats))
