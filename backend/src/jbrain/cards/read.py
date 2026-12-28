"""Reading cards out of a frame with the box's vision model (`vision.cards`).

Every call is `local_only`: a frame shows the owner's table, hands and room, so a route moved
to a cloud model is refused rather than followed. Only the identity read off the card ever
leaves the box, and that happens later, in `catalog`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import structlog

from jbrain.ingest.imageprep import downscale_for_vision
from jbrain.llm import LlmImage, LlmRouter
from jbrain.llm.promptfile import load_prompt

log = structlog.get_logger()

_DIR = Path(__file__).parent / "prompts"
_READ = load_prompt(_DIR / "vision_cards.prompt")
_NUMBER = load_prompt(_DIR / "vision_cards_number.prompt")
CARDS_TASK = _READ.name

FINISHES = ("holo", "reverse_holo", "non_holo", "unknown")
SLAB_COMPANIES = ("PSA", "CGC", "BGS", "SGC")
SLAB_GRADES = ("10", "9.5", "9", "8.5", "8", "7", "6", "5", "4", "3", "2", "1")
KINDS = ("pokemon", "trainer", "energy", "other_game")
CONDITIONS = ("NM", "LP", "MP", "HP", "unknown")
# Under this, the number is read again from an enlarged strip of the flattened card: the
# Dec 21 chat read "064/128" as "054/128" from the whole photo and only a zoom settled it.
REREAD_BELOW = 0.8


@dataclass(frozen=True)
class CardRead:
    """What the model read off one card. `corners` are normalized to 0..1 of the frame."""

    corners: tuple[tuple[float, float], ...]
    kind: str
    name: str
    number: str | None
    set_name: str | None
    illustrator: str | None
    hp: int | None
    attacks: tuple[str, ...]
    rarity: str | None
    first_edition: bool
    condition: str
    condition_notes: str
    confidence: float
    number_confidence: float
    # A card in a grading company's slab: the company and grade printed on its label.
    slab_company: str | None = None
    slab_grade: str | None = None
    # holo, reverse_holo, non_holo or unknown: which finish of the printing this copy is.
    finish: str = "unknown"


def _image(jpeg: bytes) -> LlmImage:
    data, media_type = downscale_for_vision(jpeg, "image/jpeg")
    return LlmImage(media_type=media_type, data=base64.b64encode(data).decode("ascii"))


def _text(value: Any, limit: int = 120) -> str | None:
    if not isinstance(value, str):
        return None
    # Control characters (a NUL above all) are refused by Postgres text: the read is text a
    # printed card can steer, so it never gets to wedge the stack's save.
    printable = "".join(ch for ch in value if ch.isprintable() or ch.isspace())
    cleaned = " ".join(printable.split())[:limit]
    return cleaned or None


def _unit(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(max(number, 0.0), 1.0)


def _corners(raw: Any) -> tuple[tuple[float, float], ...]:
    """0..1000 from the model to 0..1, clamped; anything but four pairs is no outline."""
    if not isinstance(raw, list) or len(raw) != 4:
        return ()
    out: list[tuple[float, float]] = []
    for point in raw:
        if not isinstance(point, list) or len(point) != 2:
            return ()
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            return ()
        out.append((min(max(x / 1000, 0.0), 1.0), min(max(y / 1000, 0.0), 1.0)))
    return tuple(out)


def parse_cards(parsed: Any) -> list[CardRead]:
    """The model's answer as reads, dropping any entry without a name. Lenient on types,
    because one malformed card must not cost the rest of the frame."""
    if not isinstance(parsed, dict) or not isinstance(parsed.get("cards"), list):
        return []
    reads: list[CardRead] = []
    for raw in parsed["cards"]:
        if not isinstance(raw, dict):
            continue
        name = _text(raw.get("name"))
        if name is None:
            continue
        hp = raw.get("hp")
        # An int4 column, and no card prints four digits of HP.
        hp_ok = isinstance(hp, int) and not isinstance(hp, bool) and 0 < hp < 10_000
        raw_attacks = raw.get("attacks")
        attacks: list[Any] = raw_attacks if isinstance(raw_attacks, list) else []
        kind = raw.get("kind")
        condition = raw.get("condition")
        company = raw.get("slab_company")
        company = company.strip().upper() if isinstance(company, str) else None
        company = "BGS" if company == "BECKETT" else company
        grade = _text(raw.get("slab_grade"), 8)
        grade = grade.removesuffix(".0") if grade else None
        # Both or neither: a company with no readable grade, or a grade off the card's own
        # print, says nothing about what the copy sells for.
        slabbed = company in SLAB_COMPANIES and grade in SLAB_GRADES
        reads.append(
            CardRead(
                corners=_corners(raw.get("corners")),
                kind=kind if isinstance(kind, str) and kind in KINDS else "pokemon",
                name=name,
                number=_text(raw.get("number"), 24),
                set_name=_text(raw.get("set_name")),
                illustrator=_text(raw.get("illustrator")),
                hp=hp if hp_ok else None,
                attacks=tuple(a for a in (_text(x) for x in attacks) if a)[:6],
                rarity=_text(raw.get("rarity"), 60),
                first_edition=raw.get("first_edition") is True,
                condition=(
                    condition
                    if isinstance(condition, str) and condition in CONDITIONS
                    else "unknown"
                ),
                condition_notes=_text(raw.get("condition_notes"), 200) or "",
                confidence=_unit(raw.get("confidence")),
                number_confidence=_unit(raw.get("number_confidence")),
                slab_company=str(company) if slabbed else None,
                slab_grade=grade if slabbed else None,
                finish=(
                    finish
                    if isinstance(finish := raw.get("finish"), str) and finish in FINISHES
                    else "unknown"
                ),
            )
        )
    return reads


async def read_frame(router: LlmRouter, jpeg: bytes) -> list[CardRead]:
    result = await router.complete(
        CARDS_TASK,
        system=_READ.render(),
        user_text="Find and read every card front in this image.",
        images=[_image(jpeg)],
        json_schema=_READ.output_schema,
        max_tokens=int(_READ.config.get("max_tokens", 8192)),
        strength=_READ.strength,
        local_only=True,
    )
    return parse_cards(result.parsed)


async def reread_number(router: LlmRouter, read: CardRead, strip_jpeg: bytes) -> CardRead:
    """The read with its number replaced by the enlarged strip's, when the strip is the
    surer of the two. The illustrator fills in only where the first read had none."""
    result = await router.complete(
        CARDS_TASK,
        system=_NUMBER.render(),
        user_text="Read the collector number on this strip.",
        images=[_image(strip_jpeg)],
        json_schema=_NUMBER.output_schema,
        max_tokens=int(_NUMBER.config.get("max_tokens", 4096)),
        strength=_NUMBER.strength,
        local_only=True,
    )
    parsed = result.parsed if isinstance(result.parsed, dict) else {}
    number = _text(parsed.get("number"), 24)
    confidence = _unit(parsed.get("confidence"))
    if number is None or confidence <= read.number_confidence:
        return read
    log.info("cards.number_reread", before=read.number, after=number, confidence=confidence)
    return replace(
        read,
        number=number,
        number_confidence=confidence,
        illustrator=read.illustrator or _text(parsed.get("illustrator")),
    )
