"""A card scan, end to end: a video or photos in, each card read, matched and priced.

    video ─sample 6 fps─▶ frames ─motion + sharpness─▶ stills ─vision.cards─▶ reads
    reads ─flatten─▶ card crops ─(unsure number) enlarged strip re-read─▶ catalog ─▶ priced

Photos skip the first two steps: each photo is a still. The same card seen in several stills
(held twice, or in two photos) is kept once, from its surest read. The model calls run one
after another, since they share the one accelerator anyway.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

import structlog

from jbrain import media
from jbrain.cards import frames as card_frames
from jbrain.cards.catalog import CONDITION_FACTOR, CardCatalog, Lookup
from jbrain.cards.frames import Still
from jbrain.cards.read import REREAD_BELOW, CardRead, read_frame, reread_number
from jbrain.llm import LlmError, LlmRouter

log = structlog.get_logger()

# Dense enough that a card held for half a second is caught on two frames in a row.
SCAN_FPS = 6.0
# The longest side of a sampled frame: the set number must survive the downscale.
SCAN_EDGE = 1280
# Four minutes at 6 fps, held in memory as JPEGs. Past it, frames stop: a scan is a stack of
# cards, not a film.
MAX_FRAMES = 1440


@dataclass(frozen=True)
class ScannedCard:
    read: CardRead
    timestamp_ms: int | None
    crop_jpeg: bytes | None
    lookup: Lookup
    # How many stills this card was seen in: a card held twice is listed once.
    seen: int = 1

    @property
    def currency(self) -> str | None:
        match = self.lookup.match
        return match.price.currency if match is not None and match.price is not None else None

    @property
    def value(self) -> float | None:
        """Near-mint market price scaled to the copy's eyeballed condition."""
        match = self.lookup.match
        if match is None or match.price is None:
            return None
        return round(match.price.market * CONDITION_FACTOR.get(self.read.condition, 1.0), 2)


@dataclass
class ScanResult:
    cards: list[ScannedCard] = field(default_factory=list)
    frames: int = 0
    stills: int = 0
    reads: int = 0
    failed_reads: int = 0
    stage_ms: dict[str, int] = field(default_factory=dict)

    @property
    def total_value(self) -> float:
        """In dollars: a card priced only in euros (Cardmarket) is left out, not added in."""
        return round(sum(c.value or 0.0 for c in self.cards if c.currency == "USD"), 2)


def _identity(card: ScannedCard) -> str:
    match = card.lookup.match
    if match is not None:
        return f"catalog:{match.catalog_id}"
    return f"read:{card.read.name.lower()}|{(card.read.number or '').upper()}"


def _merge(cards: Sequence[ScannedCard]) -> list[ScannedCard]:
    kept: dict[str, ScannedCard] = {}
    for card in cards:
        key = _identity(card)
        prior = kept.get(key)
        if prior is None:
            kept[key] = card
            continue
        better = card if card.read.confidence > prior.read.confidence else prior
        kept[key] = ScannedCard(
            better.read, better.timestamp_ms, better.crop_jpeg, better.lookup, prior.seen + 1
        )
    return sorted(kept.values(), key=lambda c: (c.value is None, -(c.value or 0.0)))


class CardScanner:
    def __init__(self, router: LlmRouter, catalog: CardCatalog) -> None:
        self._router = router
        self._catalog = catalog

    async def _card(self, still: Still, read: CardRead, *, timed: bool) -> ScannedCard:
        crop = (
            await asyncio.to_thread(card_frames.flatten, still.jpeg, read.corners)
            if read.corners
            else None
        )
        if crop is not None and read.number_confidence < REREAD_BELOW:
            strip = await asyncio.to_thread(card_frames.number_strip, crop)
            if strip is not None:
                try:
                    read = await reread_number(self._router, read, strip)
                except LlmError as exc:
                    log.warning("cards.reread_failed", error=str(exc))
        lookup = await self._catalog.lookup(read)
        return ScannedCard(read, still.timestamp_ms if timed else None, crop, lookup)

    async def _scan(self, stills: Sequence[Still], result: ScanResult, *, timed: bool) -> None:
        started = time.perf_counter()
        found: list[ScannedCard] = []
        for still in stills:
            try:
                reads = await read_frame(self._router, still.jpeg)
            except LlmError as exc:
                log.warning("cards.read_failed", error=str(exc))
                result.failed_reads += 1
                continue
            result.reads += len(reads)
            for read in reads:
                found.append(await self._card(still, read, timed=timed))
        result.cards = _merge(found)
        result.stage_ms["read"] = round((time.perf_counter() - started) * 1000)

    async def scan_video(self, video: bytes) -> ScanResult:
        result = ScanResult()
        started = time.perf_counter()
        sampled = await media.sample_frames_at(
            video, fps=SCAN_FPS, longest_edge=SCAN_EDGE, max_frames=MAX_FRAMES
        )
        stills = await asyncio.to_thread(card_frames.pick_stills, sampled)
        result.frames, result.stills = len(sampled), len(stills)
        result.stage_ms["frames"] = round((time.perf_counter() - started) * 1000)
        await self._scan(stills, result, timed=True)
        return result

    async def scan_photos(self, photos: Sequence[bytes]) -> ScanResult:
        result = ScanResult(frames=len(photos), stills=len(photos))
        await self._scan([Still(0, p, 0.0) for p in photos], result, timed=False)
        return result
