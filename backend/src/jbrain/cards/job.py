"""The card scan as a worker action (`card_scan`), enqueued by `/api/cards` for one stack.

Runs narrowed to `general`, the stack's domain, so the job reads nothing else. Each card's
crop is kept in the blob store; the clip or photos stay where the upload put them. A failure
marks the stack `failed` with a reason rather than retrying on its own: the screen's Scan
again is the retry, and the owner is watching it.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.blob_refs import free_unreferenced
from jbrain.cards.catalog import CardCatalog
from jbrain.cards.pipeline import CardScanner, ScanResult
from jbrain.cards.repo import CARDS_DOMAIN, CardStackRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import LlmRouter
from jbrain.queue import JobEnqueuer
from jbrain.storage import BlobStore
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

CARD_SCAN_KIND = "card_scan"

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

    async def _scan(self, kind: str, sources: list[bytes]) -> ScanResult:
        # A fresh catalog per scan: its cache is for the names one scan repeats, and prices
        # move day to day.
        scanner = CardScanner(self._router, self._catalog or CardCatalog())
        if kind == "video":
            return await scanner.scan_video(sources[0])
        return await scanner.scan_photos(sources)

    async def run(self, payload: dict[str, Any], ctx: SessionContext) -> None:
        stack_id = str(payload["stack_id"])
        stack = await self._repo.get(ctx, stack_id)
        if stack is None:
            log.info("cards.scan_skipped", stack_id=stack_id, reason="stack gone")
            return
        try:
            sources = [await self._blobs.get(sha) for sha in stack.source_sha256s]
            result = await self._scan(stack.source_kind, sources)
            if result.stills and not result.reads and result.failed_reads == result.stills:
                raise RuntimeError("the vision model did not answer")
            cards = [
                (card, await self._blobs.put(card.crop_jpeg) if card.crop_jpeg else None)
                for card in result.cards
            ]
        except Exception as exc:  # noqa: BLE001 — any failure is the screen's Scan again
            log.warning("cards.scan_failed", stack_id=stack_id, error=repr(exc))
            await self._repo.fail_scan(ctx, stack_id, _reason(exc))
            return
        saved = await self._repo.save_scan(
            ctx, stack_id, cards, frames=result.frames, stills=result.stills
        )
        # A rescan's (or a deleted stack's) pictures go unless something still holds them. The
        # check runs owner-wide: the job's narrowed scope would hide a health attachment that
        # holds identical bytes (blob_refs.blob_referenced).
        orphans = [sha for _, sha in cards if sha] if saved is None else saved
        if orphans:
            async with scoped_session(self._maker, replace(ctx, owner_scoped=False)) as session:
                await free_unreferenced(session, self._blobs, orphans)
        log.info(
            "cards.scanned",
            stack_id=stack_id,
            saved=saved is not None,
            cards=len(cards),
            frames=result.frames,
            stills=result.stills,
            failed_reads=result.failed_reads,
            stage_ms=result.stage_ms,
        )


def _reason(exc: Exception) -> str:
    """Words for the screen: the error's own message where it is ours, its class otherwise."""
    if isinstance(exc, RuntimeError | ValueError) and str(exc):
        return str(exc)
    return f"the scan stopped ({type(exc).__name__})"
