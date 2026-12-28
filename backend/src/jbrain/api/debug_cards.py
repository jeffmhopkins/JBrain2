"""The card scan run from the debug console, before any screen exists (CARD_VALUES_PLAN W1).

`POST /api/debug/cards-async` takes on-box attachments (one video, or photos) and runs the
whole scan on them: stills, reads, catalog, prices. Nothing is stored. The crops come back
only when asked for, as the one way to see what the flattening did without a screen.
"""

from __future__ import annotations

import base64
import time
import uuid

from pydantic import BaseModel, Field

from jbrain.cards.catalog import Match
from jbrain.cards.pipeline import CardScanner, ScannedCard, ScanResult

# One video or a pile of photos, as a chat would hold them.
MAX_ATTACHMENTS = 30


class CardsProbeRequest(BaseModel):
    attachment_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_ATTACHMENTS)
    with_crops: bool = False


class CardPriceOut(BaseModel):
    source: str
    variant: str
    currency: str
    market: float
    low: float | None
    updated: str | None


class CardMatchOut(BaseModel):
    catalog_id: str
    name: str
    number: str
    set_name: str
    set_total: int | None
    rarity: str | None
    illustrator: str | None
    price: CardPriceOut | None


class ScannedCardOut(BaseModel):
    name: str
    number: str | None
    kind: str
    set_name: str | None
    illustrator: str | None
    hp: int | None
    rarity: str | None
    first_edition: bool
    condition: str
    condition_notes: str
    confidence: float
    number_confidence: float
    timestamp_ms: int | None
    seen: int
    value: float | None
    currency: str | None
    match: CardMatchOut | None
    candidates: list[CardMatchOut]
    # Why there is no match: what the owner would be asked about.
    question: str
    crop_jpeg_b64: str | None = None


class CardsProbeOut(BaseModel):
    kind: str  # "video" | "photos"
    frames: int
    stills: int
    reads: int
    failed_reads: int
    # Dollars only: euro-priced cards are listed with their own currency, not added in.
    total_value: float
    stage_ms: dict[str, int]
    elapsed_ms: int
    cards: list[ScannedCardOut]


def _match_out(match: Match) -> CardMatchOut:
    price = match.price
    return CardMatchOut(
        catalog_id=match.catalog_id,
        name=match.name,
        number=match.number,
        set_name=match.set_name,
        set_total=match.set_total,
        rarity=match.rarity,
        illustrator=match.illustrator,
        price=(
            CardPriceOut(
                source=price.source,
                variant=price.variant,
                currency=price.currency,
                market=price.market,
                low=price.low,
                updated=price.updated,
            )
            if price is not None
            else None
        ),
    )


def card_out(card: ScannedCard, *, with_crop: bool) -> ScannedCardOut:
    read = card.read
    return ScannedCardOut(
        name=read.name,
        number=read.number,
        kind=read.kind,
        set_name=read.set_name,
        illustrator=read.illustrator,
        hp=read.hp,
        rarity=read.rarity,
        first_edition=read.first_edition,
        condition=read.condition,
        condition_notes=read.condition_notes,
        confidence=read.confidence,
        number_confidence=read.number_confidence,
        timestamp_ms=card.timestamp_ms,
        seen=card.seen,
        value=card.value,
        currency=card.currency,
        match=_match_out(card.lookup.match) if card.lookup.match is not None else None,
        candidates=[_match_out(m) for m in card.lookup.candidates],
        question=card.lookup.reason,
        crop_jpeg_b64=(
            base64.b64encode(card.crop_jpeg).decode("ascii")
            if with_crop and card.crop_jpeg is not None
            else None
        ),
    )


def scan_out(kind: str, result: ScanResult, *, elapsed_ms: int, with_crops: bool) -> CardsProbeOut:
    return CardsProbeOut(
        kind=kind,
        frames=result.frames,
        stills=result.stills,
        reads=result.reads,
        failed_reads=result.failed_reads,
        total_value=result.total_value,
        stage_ms=result.stage_ms,
        elapsed_ms=elapsed_ms,
        cards=[card_out(c, with_crop=with_crops) for c in result.cards],
    )


async def run_scan(
    scanner: CardScanner, files: list[tuple[str, bytes]], *, with_crops: bool, started: float
) -> CardsProbeOut:
    """`files` are (media type, bytes). One video is scanned as a video; otherwise every
    file must be a photo."""
    videos = [data for media_type, data in files if media_type.startswith("video/")]
    if videos:
        if len(files) != 1:
            raise ValueError("send one video on its own, or only photos")
        result = await scanner.scan_video(videos[0])
        kind = "video"
    else:
        if any(not media_type.startswith("image/") for media_type, _ in files):
            raise ValueError("only videos and photos can be scanned")
        result = await scanner.scan_photos([data for _, data in files])
        kind = "photos"
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    return scan_out(kind, result, elapsed_ms=elapsed_ms, with_crops=with_crops)
