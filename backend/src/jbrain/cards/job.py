"""The card scan as a worker action (`card_scan`), enqueued by `/api/cards` for one stack.

Runs narrowed to `general`, the stack's domain, so the job reads nothing else. Each card's
crop is kept in the blob store; the clip or photos stay where the upload put them. A failure
marks the stack `failed` with a reason rather than retrying on its own: the screen's Scan
again is the retry, and the owner is watching it.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.blob_refs import free_unreferenced
from jbrain.cards.catalog import CardCatalog
from jbrain.cards.graded import Graded, GradedPrices
from jbrain.cards.live import StepFeed
from jbrain.cards.pipeline import CardScanner, ScanResult, SourceKind
from jbrain.cards.repo import CARDS_DOMAIN, CardStackRepo, Stack, card_key
from jbrain.cards.trace import ScanTrace
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import LlmRouter
from jbrain.queue import JobEnqueuer
from jbrain.storage import BlobStore
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

CARD_SCAN_KIND = "card_scan"
ScanMode = Literal["all", "add", "card"]
# A photo is read whole into the worker, and a stack may hold 30 of them.
MAX_PHOTO_BYTES = 50 * 1024**2

# In-code only, like `food_estimate`: the API enqueues it directly, no trigger seeds it.
CARD_SCAN_SPEC = ActionSpec(
    name=CARD_SCAN_KIND,
    version=1,
    handler=CARD_SCAN_KIND,
    domain_optional=False,
    mutating=True,
    cost_class="standard",
    dedup_key_expr="stack_id",
    description="Find, read and price every trading card in a stack's video or photos.",
    category="note",
)


async def enqueue_scan(
    jobs: JobEnqueuer,
    ctx: SessionContext,
    principal_id: str,
    stack_id: str,
    *,
    mode: ScanMode = "all",
    sources: Sequence[str] = (),
    card_id: str | None = None,
) -> None:
    """`all` scans the whole stack again; `add` scans only `sources`, just added, and keeps
    the cards it has; `card` reads one card again from its own picture."""
    payload: dict[str, Any] = {"stack_id": stack_id}
    if mode != "all":
        payload["mode"] = mode
    if sources:
        payload["sources"] = list(sources)
    if card_id is not None:
        payload["card_id"] = card_id
    await jobs.enqueue(
        ctx, CARD_SCAN_KIND, payload, principal_id=principal_id, domain_code=CARDS_DOMAIN
    )


class CardScanJob:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        router: LlmRouter,
        catalog: CardCatalog | None = None,
        *,
        graded: GradedPrices | None = None,
    ) -> None:
        self._maker = maker
        self._repo = CardStackRepo(maker)
        self._blobs = blobs
        self._router = router
        self._catalog = catalog
        self._graded = graded

    async def _scan(
        self,
        sources: list[tuple[SourceKind, bytes | Path]],
        trace: ScanTrace,
        known: Mapping[str, Graded] | None = None,
    ) -> ScanResult:
        # A fresh catalog per scan: its cache is for the names one scan repeats, and prices
        # move day to day.
        scanner = CardScanner(self._router, self._catalog or CardCatalog(), self._graded, known)
        return await scanner.scan(sources, trace)

    async def run(self, payload: dict[str, Any], ctx: SessionContext) -> None:
        stack_id = str(payload["stack_id"])
        stack = await self._repo.get(ctx, stack_id)
        if stack is None:
            log.info("cards.scan_skipped", stack_id=stack_id, reason="stack gone")
            return
        mode = payload.get("mode", "all")
        if mode == "card":
            await self._reread(ctx, stack, str(payload.get("card_id", "")))
            return
        append = mode == "add"
        wanted: set[str] | None = (
            {str(sha) for sha in payload.get("sources") or ()} if append else None
        )
        crops: dict[str, bytes] = {}

        scan_id = stack.scan_id or None

        async def store(steps: list[dict[str, Any]]) -> None:
            await self._repo.set_trace(ctx, stack_id, steps, scan_id)

        # Each scan's own run, so a screen that saw the last scan's steps never joins this
        # one's onto them; the hub matches the stack by the api's spelling of its id.
        feed = StepFeed(
            self._maker, ctx, str(uuid.UUID(stack_id)), stack.scan_id, time.time_ns() // 1_000_000
        )
        trace = ScanTrace(store, feed=feed)
        try:
            result = await self._scan(await self._sources(stack, wanted), trace, _known(stack))
            if result.stills and not result.reads and result.failed_reads == result.stills:
                raise RuntimeError("the vision model did not answer")
            crops = {
                hashlib.sha256(card.crop_jpeg).hexdigest(): card.crop_jpeg
                for card in result.cards
                if card.crop_jpeg
            }
            cards = [
                (card, hashlib.sha256(card.crop_jpeg).hexdigest() if card.crop_jpeg else None)
                for card in result.cards
            ]
            await trace.note("done", _summary(result))
            # The crops are stored inside the save, under their blob locks.
            replaced = await self._repo.save_scan(
                ctx,
                stack_id,
                cards,
                frames=result.frames,
                stills=result.stills,
                crops=crops,
                blobs=self._blobs,
                trace=trace.as_json(),
                scan_id=scan_id,
                append=append,
            )
        except Exception as exc:  # noqa: BLE001 — any failure is the screen's Scan again
            # Never left `scanning`: the screen would refuse Scan again for good. A save
            # refused by Postgres (text a printed card steered) lands here too.
            log.warning("cards.scan_failed", stack_id=stack_id, error=repr(exc))
            reason = _reason(exc)
            trace.steps = [s for s in trace.steps if s.kind != "done"]
            await trace.note("stopped", "The scan stopped", reason)
            await self._repo.fail_scan(ctx, stack_id, reason, trace.as_json(), scan_id)
            # A save that failed part way may have stored pictures its rolled-back rows no
            # longer hold.
            await self._free(ctx, list(crops))
            return
        # A rescan's pictures go unless something still holds them. The check runs
        # owner-wide: the job's narrowed scope would hide a health attachment that holds
        # identical bytes (blob_refs.blob_referenced).
        await self._free(ctx, replaced or [])
        if replaced is not None:
            await self._repo.retitle(ctx, stack_id)
        log.info(
            "cards.scanned",
            stack_id=stack_id,
            saved=replaced is not None,
            cards=len(cards),
            frames=result.frames,
            stills=result.stills,
            failed_reads=result.failed_reads,
            stage_ms=result.stage_ms,
        )

    async def _free(self, ctx: SessionContext, shas: list[str]) -> None:
        if not shas:
            return
        async with scoped_session(self._maker, replace(ctx, owner_scoped=False)) as session:
            await free_unreferenced(session, self._blobs, shas)

    async def _sources(
        self, stack: Stack, wanted: set[str] | None = None
    ) -> list[tuple[SourceKind, bytes | Path]]:
        """A clip by its stored file's path, so a long one is never read into memory; photos
        (each capped at upload) as bytes. `wanted` keeps only those just added."""
        out: list[tuple[SourceKind, bytes | Path]] = []
        for kind, sha in stack.sources:
            if wanted is not None and sha not in wanted:
                continue
            path = self._blobs.path_for(sha)
            if kind == "video":
                if not path.is_file():
                    raise RuntimeError("the clip is no longer on the box")
                out.append(("video", path))
                continue
            # The cap is the upload's, but a stack names its photos by digest alone.
            if not path.is_file():
                raise RuntimeError("a photo is no longer on the box")
            if path.stat().st_size > MAX_PHOTO_BYTES:
                raise RuntimeError("a photo is larger than 50 MB")
            out.append(("photo", await self._blobs.get(sha)))
        if not out:
            raise RuntimeError("there was nothing to scan")
        return out

    async def _reread(self, ctx: SessionContext, stack: Stack, card_id: str) -> None:
        """One card read again from its own picture (or the new one the owner gave): the read
        of the same card if the picture holds several, else the surest one."""
        card = next((c for c in stack.cards if c.id == card_id), None)
        if card is None or not card.rereading:
            log.info("cards.reread_skipped", stack_id=stack.id, card_id=card_id)
            return
        try:
            sha = card.source_sha256
            if sha is None or not await self._blobs.exists(sha):
                raise RuntimeError("its picture is no longer on the box")
            if self._blobs.path_for(sha).stat().st_size > MAX_PHOTO_BYTES:
                raise RuntimeError("the picture is larger than 50 MB")
            result = await self._scan(
                [("photo", await self._blobs.get(sha))], ScanTrace(), _known(stack)
            )
            if not result.cards:
                raise RuntimeError(
                    "the vision model did not answer"
                    if result.failed_reads
                    else "no card was found in that picture"
                )
            same = [c for c in result.cards if card_key(c.read.name, c.read.number) == card.key]
            best = (same or sorted(result.cards, key=lambda c: -c.read.confidence))[0]
            crop_sha = hashlib.sha256(best.crop_jpeg).hexdigest() if best.crop_jpeg else None
            old = await self._repo.finish_reread(
                ctx,
                stack.id,
                card.id,
                best,
                crop_sha256=crop_sha,
                crops={crop_sha: best.crop_jpeg} if crop_sha and best.crop_jpeg else None,
                blobs=self._blobs,
            )
        except Exception as exc:  # noqa: BLE001 — any failure is the card's "try again"
            log.warning("cards.reread_failed", stack_id=stack.id, card_id=card_id, error=repr(exc))
            await self._repo.fail_reread(ctx, stack.id, card.id, _reason(exc))
            return
        await self._free(ctx, [old] if old else [])
        await self._repo.retitle(ctx, stack.id)
        log.info("cards.reread", stack_id=stack.id, card_id=card_id, name=best.read.name)


def _known(stack: Stack) -> dict[str, Graded]:
    """The stack's graded prices still fresh, by product id."""
    out: dict[str, Graded] = {}
    for card in stack.cards:
        graded = card.match.graded if card.match else None
        if graded is not None and not graded.stale:
            out[graded.product_id] = graded
    return out


def _summary(result: ScanResult) -> str:
    """The trace's last word on a scan that finished."""
    cards = result.cards
    if not cards:
        return "Done: no cards found."
    n = len(cards)
    noun = "card" if n == 1 else "cards"
    priced = sum(1 for c in cards if c.value is not None)
    return f"Done: {n} {noun}, {priced} priced, ${result.total_value:,.2f} in all."


def _reason(exc: Exception) -> str:
    """Words for the screen: the error's own message where it is ours, its class otherwise."""
    if isinstance(exc, RuntimeError | ValueError) and str(exc):
        return str(exc)
    return f"the scan stopped ({type(exc).__name__})"
