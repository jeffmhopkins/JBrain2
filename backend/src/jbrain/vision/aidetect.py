"""Client for the on-box `aidetect` sidecar: open "was this made by AI?" detectors on the CPU.

Mirrors `RapidOcrClient`: a pinned base URL from config (never model-supplied) and an
injectable httpx transport so tests run with no network. The sidecar answers one shared
shape for every detector it hosts (deploy/aidetect/server.py): a verdict, each model's
probability and its own threshold call, and caveats.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx
import structlog

from jbrain.llm.admission import KIND_SIDECAR
from jbrain.llm.gpu_guard import GpuBudgetError

log = structlog.get_logger()

# What one check holds at its peak: the bigger detector's load (Smaug, measured 3.0-3.15 GB
# on a 12 MP photo), rounded up. The sidecar serializes its models, so one check never holds
# two, and this is also what its own admission asks for.
PEAK_GB = 3.5
# The text detector's (Desklib, measured 1.96-2.00 GB on a 1,040-word text), rounded up.
TEXT_PEAK_GB = 2.3

# A check loads each model from disk, scores, and frees it (the sidecar keeps nothing
# resident), so a cold check is tens of seconds on a busy box, not the OCR's one or two.
_TIMEOUT = httpx.Timeout(180.0)

Verdict = Literal["likely_ai", "likely_not_ai", "uncertain"]
_VERDICTS: frozenset[str] = frozenset({"likely_ai", "likely_not_ai", "uncertain"})


class _Ledger(Protocol):
    """The slice of `ReservationLedger` a check uses: one row for the check's life."""

    async def charge(
        self, served_model: str, *, host_gb: float, device_gb: float, kind: str = ...
    ) -> object: ...

    async def discharge(self, instance_id: str | None) -> None: ...


class AiDetectError(RuntimeError):
    """The check could not be done: the sidecar is unconfigured, unreachable, or answered
    with an error or a malformed body. `user_message` is safe to show the owner; `refused`
    means the input itself was the problem (empty, too large, not an image), so a retry of
    the same bytes would fail the same way."""

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        refused: bool = False,
        status: int = 400,
    ) -> None:
        super().__init__(message)
        # The HTTP status a refusal maps to (400 unreadable, 413 too large), so the api
        # hands the PWA the sidecar's own answer rather than flattening both to 400.
        self.status = status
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
    and an LLM load never disagree about how much room there is.

    With a `ledger`, a check also holds a reservation row for its whole life. The sidecar's
    own read of free memory is only right at the instant it reads it: an LLM load admitted a
    second later would see the room before the detector allocated it. The row is what the
    LLM admission reads, so the two can't both pass on the same free gigabytes. A refused
    row refuses the check (it never evicts a model to make room for one)."""

    def __init__(
        self,
        base_url: str,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        default_fraction: float = 0.15,
        fraction_loader: Callable[[], Awaitable[float | None]] | None = None,
        ledger: _Ledger | None = None,
    ):
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._default_fraction = default_fraction
        self._fraction_loader = fraction_loader
        self._ledger = ledger
        self._one_at_a_time = asyncio.Lock()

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
        return await self._check(
            "/detect/image",
            PEAK_GB,
            refusals=(
                "That file couldn't be read as an image.",
                "That file is too large to check.",
            ),
            content=data,
            headers={"Content-Type": media_type},
        )

    async def detect_text(self, text: str) -> AiDetectResult:
        if not self._base_url:
            raise AiDetectError("aidetect is not configured on this instance")
        if not text.strip():
            raise AiDetectError(
                "empty text", user_message="There is no text to check.", refused=True
            )
        return await self._check(
            "/detect/text",
            TEXT_PEAK_GB,
            refusals=("That text couldn't be checked.", "That text is too long to check."),
            json={"text": text},
        )

    async def _check(
        self,
        path: str,
        peak_gb: float,
        *,
        refusals: tuple[str, str],
        headers: dict[str, str] | None = None,
        **request: Any,
    ) -> AiDetectResult:
        """One check of either kind, holding a ledger row sized to `peak_gb` while it runs.
        `refusals` is what the owner reads for a 400 and for a 413."""
        fraction = await self._free_fraction()
        # One check at a time from this process, queued here WITHOUT a row: the sidecar
        # scores one at a time anyway, so N queued rows would charge N peaks for one
        # model's worth of memory, and a queued request's timeout would release its row
        # while the sidecar might still go on to load for it.
        async with self._one_at_a_time:
            instance = await self._reserve(peak_gb)
            try:
                return await self._post(
                    path,
                    refusals,
                    headers={**(headers or {}), "X-Free-Ram-Fraction": f"{fraction:g}"},
                    **request,
                )
            finally:
                await self._release(instance)

    async def _release(self, instance: str | None) -> None:
        if self._ledger is None:
            return
        try:
            await self._ledger.discharge(instance)
        except Exception as exc:  # noqa: BLE001 - the PLANNED TTL sweep collects the row
            log.warning("aidetect.discharge_failed", instance=instance, error=repr(exc))

    async def _reserve(self, peak_gb: float) -> str | None:
        if self._ledger is None:
            return None
        try:
            charge = await self._ledger.charge(
                "aidetect", host_gb=peak_gb, device_gb=peak_gb, kind=KIND_SIDECAR
            )
        except GpuBudgetError as exc:
            raise AiDetectError("the box lock was busy", user_message=_BUSY_MESSAGE) from exc
        except Exception as exc:  # noqa: BLE001 - a DB hiccup reads as unavailable, not a 500
            log.warning("aidetect.charge_failed", error=repr(exc))
            raise AiDetectError("the reservation ledger is unreachable") from exc
        decision = getattr(charge, "decision", None)
        instance = getattr(charge, "instance_id", None)
        if decision is None or not decision.admitted or instance is None:
            # A shadow ledger writes the row even when it refuses; drop it either way.
            await self._ledger.discharge(instance)
            raise AiDetectError(
                f"the ledger refused the check: {getattr(decision, 'reason', '')}",
                user_message=_SHORT_MESSAGE,
            )
        return instance

    async def _post(self, path: str, refusals: tuple[str, str], **request: Any) -> AiDetectResult:
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
                resp = await client.post(f"{self._base_url}{path}", **request)
        except httpx.HTTPError as exc:
            log.warning("aidetect.failed", error=repr(exc))
            raise AiDetectError("the aidetect sidecar is unreachable") from exc
        if resp.status_code in (400, 413):
            # The sidecar refused the input itself; nothing on retry would change that.
            raise AiDetectError(
                f"aidetect refused the input ({resp.status_code})",
                user_message=refusals[1] if resp.status_code == 413 else refusals[0],
                refused=True,
                status=resp.status_code,
            )
        if resp.status_code == 503 and _reason(resp) == "busy":
            raise AiDetectError("aidetect is scoring another check", user_message=_BUSY_CHECK)
        if resp.status_code == 503 and _reason(resp) == "memory":
            body = resp.json()
            free = float(body.get("available_bytes") or 0) / 1024**3
            raise AiDetectError(
                "aidetect skipped every model for memory",
                user_message=_SHORT_MESSAGE.replace("right now", f"right now ({free:.1f} GB free)"),
            )
        if resp.status_code != 200:
            log.warning("aidetect.failed", status=resp.status_code)
            raise AiDetectError(f"aidetect answered {resp.status_code}")
        try:
            return _parse(resp.json())
        except (ValueError, TypeError, KeyError) as exc:
            raise AiDetectError("aidetect returned a malformed response") from exc


_SHORT_MESSAGE = (
    "The box is short on memory right now, so the AI check didn't run, to keep the language"
    " models' room. Try again once a model has unloaded."
)
_BUSY_MESSAGE = "The box is busy loading a model. Try the AI check again in a moment."
_BUSY_CHECK = "The AI checker is busy with another check. Try again in a moment."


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
