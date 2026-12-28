"""The ingest_note job handler: note + attachments -> searchable chunks.

Idempotent by design: each run rebuilds the note's chunks in one transaction, so
re-enqueueing (new attachment, retry, backfill) is always safe.

A rebuilt chunk KEEPS ITS ROW when it comes back byte-identical, and hands its
references over when it does not but a surviving chunk covers it — `ingest.carryover`.
Five tables point at `app.chunks.id` and two of them cascade, so the older
delete-everything-then-insert destroyed the note's entity mentions and its published
wiki citations on every re-ingest. D6's clarification blocks made that fire on every
answered question, which is what forced the change; a body the owner actually rewrote
still gets fresh ids for the part that changed.

Runs under the owner-kind system context (queue.SYSTEM_CTX): ingestion is the
owner's own machinery and must read notes in every domain; RLS still applies,
it simply resolves to full access for the owner kind.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import bindparam, case, delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql import func

from jbrain import queue
from jbrain.db.session import scoped_session
from jbrain.ingest.carryover import ChunkShape, plan_carry_over
from jbrain.ingest.chunker import chunk_text
from jbrain.ingest.extract import (
    KIND_TEXT_LAYER,
    CachedExtract,
    ExtractorRegistry,
    default_registry,
    image_segments,
)
from jbrain.ingest.ocr import MAX_OCR_BYTES
from jbrain.ingest.transcribe_job import DEFAULT_TRANSCRIBE_MAX_BYTES
from jbrain.models.notes import (
    INGEST_HELD,
    INTEGRATION_DONE,
    INTEGRATION_SKIPPED,
    AttachmentExtract,
    Chunk,
    Note,
    is_tracker_destination,
)
from jbrain.notes.compose import compose_body
from jbrain.queue import SYSTEM_CTX
from jbrain.storage import BlobStore
from jbrain.workflow import events as wf_events

log = structlog.get_logger()

# Attachment media types the EMR-import triggers key on in the note.ingested payload
# (docs/plans/EMR_IMPORT_PLAN.md §6.0): an archive is the pre-decryption import marker,
# a decrypted PDF is the post-intake parse marker.
ZIP_MEDIA_TYPES = ("application/zip", "application/x-zip-compressed")
PDF_MEDIA_TYPE = "application/pdf"


@dataclass(frozen=True)
class _AttachmentRef:
    id: UUID
    media_type: str
    sha256: str
    filename: str
    size_bytes: int


def _shape(c: Chunk) -> ChunkShape:
    return ChunkShape(
        attachment_id=c.attachment_id,
        source_kind=c.source_kind,
        source_anchor=c.source_anchor,
        granularity=c.granularity,
        domain_code=c.domain_code,
        char_start=c.char_start,
        char_end=c.char_end,
        text=c.text,
    )


# Every table that points at a chunk and would otherwise lose the row (CASCADE) or the
# citation (SET NULL) when the note is re-chunked. `entity_mentions` is listed apart
# because its spans are chunk-relative and have to be shifted, not just repointed.
_REPOINTED = ("app.facts", "app.temporal_tokens")


async def _carry_over_chunks(session: AsyncSession, note_id: UUID, built: list[Chunk]) -> None:
    """Replace the note's chunks with `built`, keeping every reference that can be kept.

    The old code was `DELETE WHERE note_id` then insert. That is why a re-ingest wiped
    the note's entity mentions and its published wiki citations — both cascade — and
    left its facts and temporal tokens pointing at nothing. See `ingest.carryover` for
    the two rules; here is only their application, in the one order that works: the new
    rows must EXIST before anything can point at them, and the old ones must not be
    deleted until nothing does.
    """
    old = list(
        (await session.execute(select(Chunk).where(Chunk.note_id == note_id).order_by(Chunk.seq)))
        .scalars()
        .all()
    )
    plan = plan_carry_over([_shape(c) for c in old], [_shape(c) for c in built])

    kept: dict[int, Chunk] = {}
    for old_idx, new_idx in plan.reuse:
        row = old[old_idx]
        # Identical in every column the shape covers, so only its position can differ.
        row.seq = built[new_idx].seq
        kept[new_idx] = row
    session.add_all([c for j, c in enumerate(built) if j not in kept])
    # Ids are assigned on flush, and the re-anchor UPDATEs below are FK writes against
    # them.
    await session.flush()

    for old_idx, new_idx in plan.reanchor:
        source, target = old[old_idx], kept.get(new_idx, built[new_idx])
        await _repoint(session, source, target)

    doomed = [c.id for i, c in enumerate(old) if i not in plan.reused_old]
    if doomed:
        await session.execute(delete(Chunk).where(Chunk.id.in_(doomed)))


async def _repoint(session: AsyncSession, source: Chunk, target: Chunk) -> None:
    """Hand one doomed chunk's references to the surviving chunk that covers it."""
    shift = (source.char_start or 0) - (target.char_start or 0)
    for table in _REPOINTED:
        await session.execute(
            text(f"UPDATE {table} SET chunk_id = :new WHERE chunk_id = :old"),  # noqa: S608
            {"new": target.id, "old": source.id},
        )
    # Chunk-RELATIVE spans (analysis.pipeline._locate indexes into chunk.text), so the
    # move is only exact because the target covers the source; `carryover` will not
    # propose one that does not.
    await session.execute(
        text(
            "UPDATE app.entity_mentions"
            " SET chunk_id = :new, char_start = char_start + :shift,"
            "     char_end = char_end + :shift"
            " WHERE chunk_id = :old"
        ),
        {"new": target.id, "old": source.id, "shift": shift},
    )
    # Guarded by domain and note even though `carryover` already matched on both: the
    # `wiki_citation_firewall` trigger RAISES on a mismatch, and an aborted transaction
    # here would fail the whole ingest rather than lose one citation.
    await session.execute(
        text(
            "UPDATE app.wiki_citations SET chunk_id = :new"
            " WHERE chunk_id = :old AND note_id = :note AND domain_code = :domain"
        ),
        {
            "new": target.id,
            "old": source.id,
            "note": target.note_id,
            "domain": target.domain_code,
        },
    )


class IngestPipeline:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        registry: ExtractorRegistry | None = None,
        *,
        transcribe_enabled: bool = False,
        transcribe_max_bytes: int = DEFAULT_TRANSCRIBE_MAX_BYTES,
    ):
        self._maker = maker
        self._blobs = blobs
        self._registry = registry or default_registry()
        # Audio transcription is an opt-in backend (Parakeet on tts-stt): when it
        # is unconfigured, audio attachments enqueue no job and simply yield no
        # chunks — never a queued transcribe_attachment with no handler-reachable
        # model. The worker flips this on when settings.stt_url is set.
        self._transcribe_enabled = transcribe_enabled
        self._transcribe_max_bytes = transcribe_max_bytes

    async def ingest_note(self, payload: dict[str, Any]) -> None:
        """Handle an ingest_note job: {note_id}; missing note is a no-op."""
        note_id = str(payload["note_id"])

        async with scoped_session(self._maker, SYSTEM_CTX) as session:
            note = (
                await session.execute(select(Note).where(Note.id == note_id))
            ).scalar_one_or_none()
            if note is None or note.deleted_at is not None:
                log.info("ingest.skipped", note_id=note_id, reason="missing or deleted")
                return
            if note.ingest_state == INGEST_HELD:
                # Waiting on the owner's approval (a meal photo): a job queued by any path
                # (a clarification, an attachment) must not index what he may still discard.
                log.info("ingest.skipped", note_id=note_id, reason="held")
                return
            if is_tracker_destination(note.destination):
                # A meal or weigh-in note is the tracker's record, not knowledge: settle it
                # here, terminal, with no chunks, embeddings, OCR or note.ingested — so
                # nothing extracts from it, integrates it or opens a conversation asking
                # about it (FOOD_TRACKER_PLAN.md §3). Chunks it got before this rule are
                # left for the owner's tracker purge rather than deleted under him.
                note.ingest_state = "indexed"
                note.indexed_at = datetime.now(UTC)
                note.integration_state = INTEGRATION_SKIPPED
                log.info("ingest.quiet", note_id=note_id, destination=note.destination)
                return
            note.ingest_state = "processing"
            # D7: the composed text, so a clarification block is a CHUNK of this note.
            # Without it a fact extracted from an owner's answer has no chunk to cite,
            # `wiki/builder.py`'s INNER JOIN drops it, and the graph stops re-deriving
            # from notes alone. Appended after the body, so every existing chunk offset
            # into the original text is unmoved.
            body = compose_body(note.body, note.clarifications)
            domain = note.domain_code
            destination = note.destination
            attachments_expected = note.attachments_expected
            attachments = [
                _AttachmentRef(
                    id=a.id,
                    media_type=a.media_type,
                    sha256=a.sha256,
                    filename=a.filename,
                    size_bytes=a.size_bytes,
                )
                for a in note.attachments
            ]
            extracts = await self._load_extracts(session, attachments)

        try:
            chunks = await self._build_chunks(note_id, domain, body, attachments, extracts)
            async with scoped_session(self._maker, SYSTEM_CTX) as session:
                await _carry_over_chunks(session, UUID(note_id), chunks)
                await session.execute(
                    update(Note)
                    .where(Note.id == note_id)
                    .values(
                        ingest_state="indexed",
                        indexed_at=func.now(),
                        # A re-ingest of an already-integrated note (an edit, or the
                        # OCR handler's re-describe) rebuilt the chunks, so the graph
                        # is now stale: flip 'integrated' -> 'stale' so it is eligible
                        # again under `integration_state <> 'integrated'` — both the
                        # engine dispatcher's _already_active skip and the integration
                        # reconciler key on that, and without the reset a re-delivered
                        # note.ingested for the SAME unchanged note would be skipped but
                        # so would this genuine re-integration. Pre-cutover the direct
                        # integrate enqueue re-ran unconditionally; this preserves that.
                        integration_state=case(
                            # `skipped` too: a note that stopped being a tracker note
                            # was never read, and now must be.
                            (Note.integration_state.in_(INTEGRATION_DONE), "stale"),
                            else_=Note.integration_state,
                        ),
                    )
                )
        except Exception:
            async with scoped_session(self._maker, SYSTEM_CTX) as session:
                await session.execute(
                    update(Note).where(Note.id == note_id).values(ingest_state="failed")
                )
            raise
        # Embedding is a follow-up job, not part of ingest: 'indexed' keeps
        # meaning chunked + FTS-ready, and a dead embed container can't block
        # keyword search. Re-ingest re-enqueues because the rebuilt chunks
        # all start with NULL embeddings.
        await queue.enqueue(self._maker, SYSTEM_CTX, "embed_note", {"note_id": note_id})
        # Vision OCR rides the same doctrine: images whose cache is empty get
        # an async ocr_attachment job; the handler re-enqueues ingest_note, so
        # the cache check is what keeps that loop from spinning.
        # Attachments that yielded a text layer this ingest — a PDF absent here is a
        # scan and routes to page-OCR (§6.2), not left as an empty attachment.
        text_layer_ids = {
            c.attachment_id
            for c in chunks
            if c.attachment_id is not None and c.source_kind == KIND_TEXT_LAYER
        }
        outstanding = await self._enqueue_ocr_jobs(
            note_id, attachments, set(extracts), text_layer_ids
        )
        # Audio rides the identical doctrine: an uncached audio attachment gets an
        # async transcribe_attachment job whose handler re-ingests, so the cache
        # check is what keeps that loop from spinning. Its outstanding ids join the
        # OCR set — analysis waits on EITHER backend.
        outstanding |= await self._enqueue_transcribe_jobs(note_id, attachments, set(extracts))
        # Extraction is likewise a follow-up job (ingest stays LLM-free,
        # docs/reference/ANALYSIS.md), gated on outstanding vision WORK — never on
        # extract kinds or the image-analysis mode: a mode flip on a cached
        # attachment enqueues no job and must not block analysis. While OCR is
        # outstanding the OCR handler's re-ingest re-emits this event with its OCR
        # text, so an image note is extracted once. The queued-only dedup is now the
        # dispatcher's job (_already_active): a RUNNING analyze may have read stale
        # chunks, so it never suppresses a fresh pass; a queued twin does, and so does
        # an integrated note — but a re-ingest just flipped 'integrated' -> 'stale'
        # above, so this re-emission re-integrates and only a duplicate event for an
        # unchanged note is suppressed. Single-worker invariant: the OCR handler
        # re-ingests before its own job completes, which is safe single-threaded —
        # under multi-worker the gate could see that originating job as running and
        # defer forever. TODO(queue): triggered_by_job exclusion if multi-worker lands.
        # Capture posts the note and its attachments as SEPARATE requests, so this
        # ingest can run before a promised attachment has been uploaded — seeing zero
        # attachments and no outstanding OCR, it would emit note.ingested and drive a
        # blind body-only integration the OCR re-run then redoes (and briefly shows the
        # wrong analysis). `attachments_expected` is the client's create-time hint of
        # how many files are coming; while fewer are present the note is not settled,
        # so defer the emit. The uploading attachment's own ingest re-drives this once
        # it lands (and then the OCR gate above takes over), and the integration
        # reconciler's settle window (queue.backfill_pending_integration) bounds a
        # promised attachment that never arrives. Absent/0 hint = today's behavior.
        attachments_settled = len(attachments) >= attachments_expected
        if (
            attachments_settled
            and not outstanding
            and not await queue.has_active_analysis(
                self._maker, SYSTEM_CTX, note_id, statuses=("queued",)
            )
        ):
            # W2·C cutover: emit the note.ingested event that DRIVES integration — the
            # dispatcher resolves it to the integrate pipeline and enqueues the job
            # (with the same queued-only / already-integrated dedup the direct enqueue
            # carried, now in dispatcher._already_active). The direct integrate enqueue
            # is gone; only the event remains. domain is the note's fail-closed E2
            # stamp; the worker has no per-content principal, so the emit resolves the
            # owner principal. Best-effort — a failed emit never disturbs ingestion;
            # the recurring integration reconciler (backfill_pending_integration) is the
            # safety net for a dropped event. The has_active_analysis gate above stays
            # as a cheap pre-filter (skip emitting when a queued integrate already
            # exists), but the dispatcher's dedup is the authoritative once-only.
            # The payload carries the pre-decryption markers the EMR-import triggers key
            # on (docs/plans/EMR_IMPORT_PLAN.md §6.0/§12.2 #4): `destination` +
            # whether the note currently holds an archive vs a decrypted PDF. These are
            # visible on the raw/ingested note, so the trigger stays a precise
            # user-chosen marker via `payload_equals` — never a body-text guess. Extra
            # keys are inert for every other note.ingested trigger (payload_equals is a
            # subset match; forward_keys still defaults to {note_id}).
            await wf_events.emit_event(
                self._maker,
                SYSTEM_CTX,
                type=wf_events.NOTE_INGESTED,
                domain_code=domain,
                payload={
                    "note_id": note_id,
                    "destination": destination,
                    "has_zip_attachment": any(a.media_type in ZIP_MEDIA_TYPES for a in attachments),
                    "has_pdf_attachment": any(a.media_type == PDF_MEDIA_TYPE for a in attachments),
                },
                enqueued=wf_events.shadow_enqueued("note_converse", {"note_id": note_id}),
            )
        log.info("ingest.indexed", note_id=note_id, chunks=len(chunks))

    async def _load_extracts(
        self, session: AsyncSession, attachments: list[_AttachmentRef]
    ) -> dict[UUID, list[CachedExtract]]:
        """The vision-extract cache for these attachments, keyed by id."""
        if not attachments:
            return {}
        rows = (
            await session.execute(
                select(AttachmentExtract).where(
                    AttachmentExtract.attachment_id.in_([a.id for a in attachments])
                )
            )
        ).scalars()
        extracts: dict[UUID, list[CachedExtract]] = {}
        for row in rows:
            extracts.setdefault(row.attachment_id, []).append(
                CachedExtract(
                    kind=row.kind,
                    text=row.text,
                    anchor=row.source_anchor,
                    confidence=row.confidence if row.confidence is not None else 0.0,
                    tool=row.tool,
                )
            )
        return extracts

    async def _enqueue_ocr_jobs(
        self,
        note_id: str,
        attachments: list[_AttachmentRef],
        cached: set[UUID],
        text_layer_ids: set[UUID],
    ) -> set[str]:
        """One ocr_attachment job per image — or per SCANNED PDF (a PDF that produced
        no text-layer chunk, §6.2) — with no cache rows yet; returns the attachment ids
        with OCR work outstanding after this run (newly enqueued + already
        queued/running) — the analysis gate's input.

        Oversized images are skipped at enqueue time (the per-task size
        budget, docs/reference/ANALYSIS.md "Dispatcher-level policy") — deliberately
        without a cache row, so a re-uploaded smaller file OCRs normally;
        they are never outstanding, so they never block analysis. An already
        queued/running job suppresses duplicates the same way the startup
        backfills do. The active check spans ALL the note's images, not just
        cache-less candidates: an in-flight on-demand re-describe of a cached
        attachment is outstanding work too.
        """

        def is_scanned_pdf(att: _AttachmentRef) -> bool:
            # A PDF that produced no text-layer chunk this ingest is a scan (§6.2):
            # route it to page-OCR, not left as an empty attachment. Not size-capped
            # like an image — each page is downscaled independently before the model.
            return att.media_type == PDF_MEDIA_TYPE and att.id not in text_layer_ids

        # The full candidate set (for the outstanding-jobs check) is every image + every
        # scanned PDF, cached or not — an in-flight re-run is outstanding work too.
        vision_ids = [
            str(a.id) for a in attachments if a.media_type.startswith("image/") or is_scanned_pdf(a)
        ]
        candidates: list[_AttachmentRef] = []
        for att in attachments:
            if att.id in cached:
                continue
            if att.media_type.startswith("image/"):
                if att.size_bytes > MAX_OCR_BYTES:
                    log.warning(
                        "ingest.ocr_skipped_too_large",
                        attachment_id=str(att.id),
                        size_bytes=att.size_bytes,
                        cap_bytes=MAX_OCR_BYTES,
                    )
                    continue
                candidates.append(att)
            elif is_scanned_pdf(att):
                candidates.append(att)
        if not vision_ids:
            return set()
        async with scoped_session(self._maker, SYSTEM_CTX) as session:
            outstanding = set(
                (
                    await session.execute(
                        text(
                            "SELECT payload->>'attachment_id' FROM app.jobs"
                            " WHERE kind = 'ocr_attachment'"
                            " AND status IN ('queued', 'running')"
                            " AND payload->>'attachment_id' IN :ids"
                        ).bindparams(bindparam("ids", expanding=True)),
                        {"ids": vision_ids},
                    )
                ).scalars()
            )
        for att in candidates:
            if str(att.id) in outstanding:
                continue
            await queue.enqueue(
                self._maker, SYSTEM_CTX, "ocr_attachment", {"attachment_id": str(att.id)}
            )
            outstanding.add(str(att.id))
            log.info("ingest.ocr_enqueued", note_id=note_id, attachment_id=str(att.id))
        return outstanding

    async def _enqueue_transcribe_jobs(
        self, note_id: str, attachments: list[_AttachmentRef], cached: set[UUID]
    ) -> set[str]:
        """The audio twin of _enqueue_ocr_jobs: one transcribe_attachment job per
        audio attachment with no cache rows yet; returns the attachment ids with
        transcription outstanding after this run (newly enqueued + already
        queued/running). No-op when speech-to-text is unconfigured — audio
        then yields no chunks rather than a job with no reachable model.

        Oversized files are skipped at enqueue time (the per-task budget,
        docs/reference/ANALYSIS.md), deliberately without a cache row, so a smaller
        re-upload transcribes normally; they are never outstanding, so they never
        block analysis.
        """
        if not self._transcribe_enabled:
            return set()
        audio_ids = [str(a.id) for a in attachments if a.media_type.startswith("audio/")]
        if not audio_ids:
            return set()
        candidates: list[_AttachmentRef] = []
        for att in attachments:
            if not att.media_type.startswith("audio/") or att.id in cached:
                continue
            if att.size_bytes > self._transcribe_max_bytes:
                log.warning(
                    "ingest.transcribe_skipped_too_large",
                    attachment_id=str(att.id),
                    size_bytes=att.size_bytes,
                    cap_bytes=self._transcribe_max_bytes,
                )
                continue
            candidates.append(att)
        async with scoped_session(self._maker, SYSTEM_CTX) as session:
            outstanding = set(
                (
                    await session.execute(
                        text(
                            "SELECT payload->>'attachment_id' FROM app.jobs"
                            " WHERE kind = 'transcribe_attachment'"
                            " AND status IN ('queued', 'running')"
                            " AND payload->>'attachment_id' IN :ids"
                        ).bindparams(bindparam("ids", expanding=True)),
                        {"ids": audio_ids},
                    )
                ).scalars()
            )
        for att in candidates:
            if str(att.id) in outstanding:
                continue
            await queue.enqueue(
                self._maker, SYSTEM_CTX, "transcribe_attachment", {"attachment_id": str(att.id)}
            )
            outstanding.add(str(att.id))
            log.info("ingest.transcribe_enqueued", note_id=note_id, attachment_id=str(att.id))
        return outstanding

    async def _build_chunks(
        self,
        note_id: str,
        domain: str,
        body: str,
        attachments: list[_AttachmentRef],
        extracts: dict[UUID, list[CachedExtract]],
    ) -> list[Chunk]:
        seq = 0
        chunks: list[Chunk] = []

        def add(
            text_chunks: Any, *, attachment_id: UUID | None, source_kind: str, anchor: str | None
        ) -> None:
            nonlocal seq
            for tc in text_chunks:
                chunks.append(
                    Chunk(
                        note_id=UUID(note_id),
                        attachment_id=attachment_id,
                        domain_code=domain,
                        granularity=tc.granularity,
                        seq=seq,
                        char_start=tc.char_start,
                        char_end=tc.char_end,
                        source_kind=source_kind,
                        source_anchor=anchor,
                        text=tc.text,
                    )
                )
                seq += 1

        add(chunk_text(body), attachment_id=None, source_kind="note", anchor=None)
        for att in attachments:
            if att.id in extracts:
                # The image chain: a pure read over the vision-extract cache
                # (docs/reference/ANALYSIS.md "Attachments") — OCR/captioning already
                # ran in the ocr_attachment job, never here.
                segments = image_segments(extracts[att.id])
            elif self._registry.extractor_for(att.media_type) is not None:
                data = await self._blobs.get(att.sha256)
                # Extraction is CPU-bound (PDF parsing); keep it off the
                # event loop.
                segments = await asyncio.to_thread(self._registry.extract, att.media_type, data)
            else:
                continue
            for segment in segments:
                add(
                    chunk_text(segment.text),
                    attachment_id=att.id,
                    source_kind=segment.kind,
                    anchor=segment.anchor or att.filename,
                )
        return chunks
