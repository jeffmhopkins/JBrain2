"""The card scan as a worker action (`card_scan`), enqueued by `/api/cards` for one stack.

Runs narrowed to `general`, the stack's domain, so the job reads nothing else. Each card's
crop is kept in the blob store; the clip or photos stay where the upload put them. A failure
marks the stack `failed` with a reason rather than retrying on its own: the screen's Scan
again is the retry, and the owner is watching it.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.blob_refs import free_unreferenced
from jbrain.cards.catalog import CardCatalog
from jbrain.cards.pipeline import CardScanner, ScanResult
from jbrain.cards.repo import CARDS_DOMAIN, CardStackRepo, Stack
from jbrain.cards.trace import ScanTrace
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import LlmRouter
from jbrain.queue import JobEnqueuer
from jbrain.storage import BlobStore
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

CARD_SCAN_KIND = "card_scan"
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
    jobs: JobEnqueuer, ctx: SessionContext, principal_id: str, stack_id: str
) -> None:
    await jobs.enqueue(
        ctx,
        CARD_SCAN_KIND,
        {"stack_id": stack_id},
        principal_id=principal_id,
        domain_code=CARDS_DOMAIN,
    )


class CardScanJob:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        router: LlmRouter,
        catalog: CardCatalog | None = None,
    ) -> None:
        self._maker = maker
        self._repo = CardStackRepo(maker)
        self._blobs = blobs
        self._router = router
        self._catalog = catalog

    async def _scan(self, sources: list[bytes] | Path, trace: ScanTrace) -> ScanResult:
        # A fresh catalog per scan: its cache is for the names one scan repeats, and prices
        # move day to day.
        scanner = CardScanner(self._router, self._catalog or CardCatalog())
        if isinstance(sources, Path):
            return await scanner.scan_video(sources, trace)
        return await scanner.scan_photos(sources, trace)

    async def run(self, payload: dict[str, Any], ctx: SessionContext) -> None:
        stack_id = str(payload["stack_id"])
        stack = await self._repo.get(ctx, stack_id)
        if stack is None:
            log.info("cards.scan_skipped", stack_id=stack_id, reason="stack gone")
            return
        crops: dict[str, bytes] = {}

        scan_id = stack.scan_id or None

        async def store(steps: list[dict[str, Any]]) -> None:
            await self._repo.set_trace(ctx, stack_id, steps, scan_id)

        trace = ScanTrace(store)
        try:
            result = await self._scan(await self._sources(stack), trace)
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

    async def _sources(self, stack: Stack) -> list[bytes] | Path:
        """A clip by its stored file's path, so a long one is never read into memory; photos
        (each capped at upload) as bytes."""
        if stack.source_kind == "video":
            path = self._blobs.path_for(stack.source_sha256s[0])
            if not path.is_file():
                raise RuntimeError("the clip is no longer on the box")
            return path
        for sha in stack.source_sha256s:
            # The cap is the upload's, but a stack names its photos by digest alone.
            if self._blobs.path_for(sha).stat().st_size > MAX_PHOTO_BYTES:
                raise RuntimeError("a photo is larger than 50 MB")
        return [await self._blobs.get(sha) for sha in stack.source_sha256s]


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
