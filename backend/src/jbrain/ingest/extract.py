"""Attachment extraction dispatcher (docs/reference/ANALYSIS.md, "the analysis dispatcher").

Every attachment routes by media type to a registered extractor; every
extractor implements the same protocol and returns provenanced segments, so
future backends (transcription, local Tesseract) are registry entries, not
new code paths. Media types with no registered backend extract to nothing
rather than failing the pipeline.

The image chain is the exception to the bytes-in interface: vision OCR and
captioning run in the async ocr_attachment job (capture-to-searchable never
waits on a cloud LLM), and ingest consumes their cached products via
image_segments — a pure read over app.attachment_extracts, no LLM here.

Extractors are synchronous CPU work; the pipeline runs them off the event
loop via asyncio.to_thread.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, cast

import pymupdf

# Segment kinds mirror app.chunks.source_kind (sans 'note', which is the body).
KIND_TEXT_LAYER = "text-layer"
KIND_OCR = "ocr"
KIND_TRANSCRIPT = "transcript"
KIND_CAPTION = "caption"


@dataclass(frozen=True)
class Segment:
    """Extracted text with provenance: where in the media it came from."""

    kind: str
    text: str
    anchor: str | None = None  # e.g. "page 3", "02:13" — None for whole-file
    confidence: float = 1.0


class ExtractorProtocol(Protocol):
    def extract(self, data: bytes) -> list[Segment]: ...


class TextExtractor:
    """text/*: best-effort UTF-8 decode; lossy bytes are replaced, not fatal."""

    def extract(self, data: bytes) -> list[Segment]:
        body = data.decode("utf-8", errors="replace").strip()
        if not body:
            return []
        return [Segment(kind=KIND_TEXT_LAYER, text=body)]


class PdfTextLayerExtractor:
    """application/pdf: per-page text layer via PyMuPDF.

    TODO(vision): pages without a text layer (scans) still produce no
    segment. The spec routes them through the image chain (docs/reference/ANALYSIS.md
    "Attachments": pages without one render to images -> image chain); doing
    that here means per-page rows in the attachment_extracts cache and a
    page-aware ocr_attachment job — a follow-up, not a registry tweak.
    """

    def extract(self, data: bytes) -> list[Segment]:
        segments: list[Segment] = []
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            for number in range(1, doc.page_count + 1):
                # get_text's return type varies by option; "text" is always str.
                page_text = cast(str, doc.load_page(number - 1).get_text("text")).strip()
                if page_text:
                    segments.append(
                        Segment(kind=KIND_TEXT_LAYER, text=page_text, anchor=f"page {number}")
                    )
        return segments


@dataclass(frozen=True)
class CachedExtract:
    """One app.attachment_extracts row, as the image chain consumes it."""

    kind: str
    text: str
    anchor: str | None
    confidence: float
    # provider:model provenance (`"rapidocr"` for the deterministic engine). Drives the
    # dual-engine OCR selection below (docs/plans/RAPIDOCR_PLAN.md).
    tool: str = ""


# The deterministic RapidOCR engine's tool tag — the cross-validation stores its
# transcription as a second `kind="ocr"` row alongside the VLM's.
_RAPIDOCR_TOOL = "rapidocr"


# The OCR prompt asks for no output when an image has no text, but the model still answers
# "This image contains no legible text." That sentence must not chunk as the image's text
# or outrank a RapidOCR reading. Only a reply that is wholly such a sentence counts, so a
# sign or screenshot that says "No text messages" is kept.
_NO_TEXT_SENTENCES = re.compile(
    r"(?:(?:this|the) (?:image|picture|photo|page|screenshot) )?"
    r"(?:(?:contains|has|shows) no|(?:does not|doesn't) (?:contain|have|show) any"
    r"|there is no|there's no|i (?:do not|don't|cannot|can't) see any|no)"
    r" (?:legible |readable |visible |discernible )?(?:text|writing|words)"
    r"(?: (?:found|detected|visible|present|at all))?"
    r"(?: (?:in|on) (?:this|the) (?:image|picture|photo|page|screenshot))?"
)


def is_no_text_reply(text: str) -> bool:
    """Whether a vision transcription only reports that the image had no text."""
    norm = " ".join(text.lower().replace("’", "'").split()).strip(" .!()[]")
    return bool(norm) and _NO_TEXT_SENTENCES.fullmatch(norm) is not None


def _has_text(e: CachedExtract) -> bool:
    # A VLM row cached before replies like that were stored empty still says so.
    if e.kind == "ocr" and e.tool != _RAPIDOCR_TOOL and is_no_text_reply(e.text):
        return False
    return bool(e.text.strip())


def _prefer_ocr(candidate: CachedExtract, current: CachedExtract) -> bool:
    """Between two `ocr` rows for the same anchor (the VLM's reading and RapidOCR's
    deterministic transcription), which chunks? Prefer text over empty first, then the
    vision model. On the box's own pictures (nutrition labels, appointment screenshots,
    a visit summary) every side-by-side had the VLM equal or ahead: RapidOCR fuses words
    ("Total Sugars1og"), misreads digits ("Cholesterol Oig") and scrambles two-column
    labels, and the fact pipeline mined those errors. RapidOCR stays the fallback when
    the model read nothing, and its row stays in the cache as the cross-check."""
    cand_text, cur_text = _has_text(candidate), _has_text(current)
    if cand_text != cur_text:
        return cand_text
    cand_vlm = candidate.tool != _RAPIDOCR_TOOL
    if cand_vlm != (current.tool != _RAPIDOCR_TOOL):
        return cand_vlm
    return False  # stable — keep the first seen


def image_segments(extracts: Iterable[CachedExtract]) -> list[Segment]:
    """The image chain: provenanced segments from the vision-extract cache.

    Pure cache read — the ocr_attachment job is the only thing that ever
    calls a vision model. An empty-text row (an image with no legible text)
    yields no segment, but its presence in the cache is still what keeps
    re-ingest from re-enqueueing OCR.

    Dual-engine OCR (docs/plans/RAPIDOCR_PLAN.md): the cross-validation stores BOTH the VLM
    `ocr` row and RapidOCR's `tool="rapidocr"` row. Exactly one is chunked per anchor —
    `_prefer_ocr` picks the vision model's reading when it has text, and RapidOCR's only
    when the model read nothing — while preserving original order.
    """
    rows = list(extracts)
    winner: dict[str | None, CachedExtract] = {}
    for e in rows:
        if e.kind != "ocr":
            continue
        current = winner.get(e.anchor)
        if current is None or _prefer_ocr(e, current):
            winner[e.anchor] = e
    segments: list[Segment] = []
    for e in rows:
        if not _has_text(e):
            continue
        if e.kind == "ocr" and winner.get(e.anchor) is not e:
            continue  # a non-chosen duplicate OCR row (the VLM row when RapidOCR won)
        segments.append(
            Segment(kind=e.kind, text=e.text.strip(), anchor=e.anchor, confidence=e.confidence)
        )
    return segments


class ExtractorRegistry:
    """Routes media types to extractors by longest matching prefix.

    Prefix keys ("text/") catch families; exact keys ("application/pdf")
    catch single types. Unrouted media extracts to [] by design.
    """

    def __init__(self) -> None:
        self._extractors: dict[str, ExtractorProtocol] = {}

    def register(self, media_type_prefix: str, extractor: ExtractorProtocol) -> None:
        self._extractors[media_type_prefix] = extractor

    def extractor_for(self, media_type: str) -> ExtractorProtocol | None:
        candidates = [p for p in self._extractors if media_type.startswith(p)]
        if not candidates:
            return None
        return self._extractors[max(candidates, key=len)]

    def extract(self, media_type: str, data: bytes) -> list[Segment]:
        extractor = self.extractor_for(media_type)
        return [] if extractor is None else extractor.extract(data)


def default_registry() -> ExtractorRegistry:
    registry = ExtractorRegistry()
    registry.register("text/", TextExtractor())
    registry.register("application/pdf", PdfTextLayerExtractor())
    return registry
