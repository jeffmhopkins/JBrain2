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
from pathlib import Path

import structlog

from jbrain import media
from jbrain.cards import frames as card_frames
from jbrain.cards.catalog import CardCatalog, Lookup, card_value
from jbrain.cards.frames import Still
from jbrain.cards.read import REREAD_BELOW, CardRead, read_frame, reread_number
from jbrain.cards.trace import ScanTrace, Step, card_label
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
        return card_value(self.lookup.match, self.read.condition)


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


def _money(value: float | None, currency: str | None) -> str:
    if value is None or currency is None:
        return "no price"
    return f"${value:,.2f}" if currency == "USD" else f"€{value:,.2f}"


def _plural(n: int, one: str) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {one}s"


def _lookup_words(card: ScannedCard) -> str:
    """What the catalog said, in the words the timeline shows."""
    match = card.lookup.match
    if match is not None:
        where = f"{match.set_name} {match.number}" if match.set_name else match.number
        price = match.price
        if price is None:
            return f"It's {match.name}, {where}. The catalog has no price for it."
        worth = _money(card.value, price.currency)
        grade = card.read.condition
        return (
            f"It's {match.name}, {where}. Worth {worth} in {grade} "
            f"({price.source} {price.variant} market {_money(price.market, price.currency)})."
        )
    if card.lookup.candidates:
        n = len(card.lookup.candidates)
        return f"{_plural(n, 'printing')} could fit, so it asks you which. {card.lookup.reason}"
    return f"No match: {card.lookup.reason or 'the catalog had nothing for it'}."


class CardScanner:
    def __init__(self, router: LlmRouter, catalog: CardCatalog) -> None:
        self._router = router
        self._catalog = catalog

    async def _card(
        self, still: Still, read: CardRead, *, timed: bool, trace: ScanTrace, seen_in: Step
    ) -> ScannedCard:
        crop = (
            await asyncio.to_thread(card_frames.flatten, still.jpeg, read.corners)
            if read.corners
            else None
        )
        label = card_label(read.name, read.number)
        if crop is not None and read.number_confidence < REREAD_BELOW:
            strip = await asyncio.to_thread(card_frames.number_strip, crop)
            if strip is not None:
                async with trace.step(
                    "zoom", f"Zooming in on {read.name}'s number", [label]
                ) as zoom:
                    try:
                        before = read.number
                        read = await reread_number(self._router, read, strip)
                        zoom.end(
                            f"Read it as {read.number}, was {before or 'unreadable'}."
                            if read.number != before
                            else f"Kept {before or 'no number'}: the closer look was no surer."
                        )
                    except LlmError as exc:
                        log.warning("cards.reread_failed", error=str(exc))
                        zoom.fail(f"The model didn't answer: {exc}")
                fresh = card_label(read.name, read.number)
                if fresh != label:
                    # The steps that knew it by its first number now name the card it became.
                    for step in (seen_in, zoom):
                        step.cards = [fresh if c == label else c for c in step.cards]
                    label = fresh
        async with trace.step("match", f"Looking up {label}", [label]) as step:
            lookup = await self._catalog.lookup(read)
            card = ScannedCard(read, still.timestamp_ms if timed else None, crop, lookup)
            step.end(_lookup_words(card))
        return card

    async def _scan(
        self, stills: Sequence[Still], result: ScanResult, *, timed: bool, trace: ScanTrace
    ) -> None:
        started = time.perf_counter()
        found: list[ScannedCard] = []
        noun = "still" if timed else "photo"
        for i, still in enumerate(stills, start=1):
            async with trace.step("read", f"Reading {noun} {i} of {len(stills)}") as step:
                try:
                    reads = await read_frame(self._router, still.jpeg)
                except LlmError as exc:
                    log.warning("cards.read_failed", error=str(exc))
                    result.failed_reads += 1
                    step.fail(f"The model didn't answer: {exc}")
                    continue
                step.cards = [card_label(r.name, r.number) for r in reads]
                step.end(
                    f"Found {_plural(len(reads), 'card')}: {', '.join(step.cards)}."
                    if reads
                    else "No card in this one."
                )
            result.reads += len(reads)
            for read in reads:
                found.append(await self._card(still, read, timed=timed, trace=trace, seen_in=step))
        result.cards = _merge(found)
        result.stage_ms["read"] = round((time.perf_counter() - started) * 1000)

    async def scan_video(self, video: bytes | Path, trace: ScanTrace | None = None) -> ScanResult:
        trace = trace or ScanTrace()
        result = ScanResult()
        started = time.perf_counter()
        async with trace.step("frames", "Pulling the held, sharp frames from the clip") as step:
            sampled = await media.sample_frames_at(
                video, fps=SCAN_FPS, longest_edge=SCAN_EDGE, max_frames=MAX_FRAMES
            )
            stills = await asyncio.to_thread(card_frames.pick_stills, sampled)
            step.end(
                f"Kept {_plural(len(stills), 'still')} of {_plural(len(sampled), 'frame')}: "
                "the moments a card was held still and sharp."
            )
        result.frames, result.stills = len(sampled), len(stills)
        result.stage_ms["frames"] = round((time.perf_counter() - started) * 1000)
        await self._scan(stills, result, timed=True, trace=trace)
        return result

    async def scan_photos(
        self, photos: Sequence[bytes], trace: ScanTrace | None = None
    ) -> ScanResult:
        result = ScanResult(frames=len(photos), stills=len(photos))
        stills = [Still(0, p, 0.0) for p in photos]
        await self._scan(stills, result, timed=False, trace=trace or ScanTrace())
        return result
