import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Double,
    Float,
    ForeignKey,
    Identity,
    Integer,
    Text,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from jbrain.models.analysis import NoteAnalysis
from jbrain.models.core import Base

# The note→graph lifecycle (docs/archive/INTEGRATOR_PLAN.md §4). Mirrored in
# migration 0029's CHECK constraint — keep the two in sync.
INTEGRATION_STATES = frozenset(
    {"pending_integration", "integrating", "integrated", "stale", "skipped"}
)


# A note created waiting on its owner's approval (a meal photo, FOOD_TRACKER_PLAN.md F4,
# migration 0394): the ingest sweep and the note.created dispatcher act only on `pending`,
# and the ingest handler refuses a held note, so nothing is chunked, extracted or cited
# until approval releases it.
INGEST_HELD = "held"

# The food tracker's own notes (FOOD_TRACKER_PLAN.md §3): a logged meal and a weigh-in.
# The destination is the marker, not a join to the tracker tables, because a weigh-in's
# note is written before its `weight_entries` row and a meal's before its approval — a
# join would see an ordinary note in that window. Capture's destination picker offers
# neither name, so only the tracker writes them. Such a note is QUIET: it is stored and
# feeds the tracker, but it is never chunked, analyzed, integrated or asked about, and
# the note stream and search leave it out. The tracker tables and Jerv's food tools are
# where it is read.
MEAL_DESTINATION = "Food"
WEIGHT_DESTINATION = "Weight"
TRACKER_DESTINATIONS = (MEAL_DESTINATION, WEIGHT_DESTINATION)
# The terminal integration state a quiet note gets instead of `integrated`: nothing read
# it, and the state says so (it is already in migration 0029's CHECK).
INTEGRATION_SKIPPED = "skipped"
# Integration states the reconcilers treat as finished.
INTEGRATION_DONE = ("integrated", INTEGRATION_SKIPPED)


def is_tracker_destination(destination: str | None) -> bool:
    return destination in TRACKER_DESTINATIONS


def not_tracker_sql(alias: str = "n") -> str:
    """A SQL predicate keeping `alias` OFF the tracker's notes, for the raw-text queries.
    Built from the constant, which is code, never input, so interpolating it is safe."""
    names = ", ".join(f"'{d}'" for d in TRACKER_DESTINATIONS)
    return f"({alias}.destination IS NULL OR {alias}.destination NOT IN ({names}))"


class Note(Base):
    __tablename__ = "notes"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    client_id: Mapped[str] = mapped_column(Text, unique=True)
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    destination: Mapped[str | None] = mapped_column(Text, nullable=True)
    body: Mapped[str] = mapped_column(Text)
    # 'indexed' means chunked + FTS-searchable; embeddings arrive in Step 3.
    ingest_state: Mapped[str] = mapped_column(Text, default="pending", server_default="pending")
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The note→graph lifecycle (INTEGRATION_STATES). An indexed note is
    # 'pending_integration' until a note_converse pass ends on it (`_mark_integrated`).
    integration_state: Mapped[str] = mapped_column(
        Text, default="pending_integration", server_default="pending_integration"
    )
    # How many attachments the client declared it will upload after creating the
    # note (migration 0154). Capture posts the note and its attachments as separate
    # requests, so the first ingest can race ahead of a not-yet-uploaded image and
    # drive a blind body-only integration; ingest defers the note.ingested emit until
    # this many attachments are present (docs/reference/ANALYSIS.md "Analysis gating").
    # 0 = no wait (a plain note, or a client that does not send the hint).
    attachments_expected: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # VESTIGIAL. The wiki's mark-and-sweep dirty bit is `entities.wiki_built`, which is
    # what the builder selects on and what 0046's triggers flip. This column has no
    # reader in the backend or the PWA; writing it re-dirties nothing.
    wiki_built: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Capture location: owner-eyes metadata, excluded from Phase 7 scoped views.
    latitude: Mapped[float | None] = mapped_column(Double, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Double, nullable=True)
    location_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # When the SERVER received the row (migration 0190). `created_at` above is the
    # CLIENT's capture time — the offline outbox flushes later, so a note can arrive
    # long after it was captured. Anything timing the note's ARRIVAL (the reconciler's
    # attachment settle window) must read this, never created_at, which a backdated
    # flush puts past the window the instant it lands. Server-stamped, never settable.
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Client's capture-time UTC offset in minutes east of UTC; lets the
    # extraction anchor be the note's LOCAL date even though created_at
    # round-trips through timestamptz as a UTC instant.
    tz_offset_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Hidden from the entry-mode home stream but still a source of truth:
    # chunks/embeddings are untouched, so the note stays searchable. NULL =
    # visible; an instant = when it was hidden. Distinct from deleted_at.
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 'human' (the default for captured notes), 'agent' (an agent-authored note enacted from a
    # Proposal — NORMAL extraction weight), or 'owner_correction' (an owner correction note,
    # Phase 6 §4: full-weight, force-supersedes + pins). source_ref attributes it to what
    # prompted it (the proposal/conversation id).
    provenance: Mapped[str] = mapped_column(Text, default="human", server_default="human")
    source_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The wiki revision an owner correction note disputes (migration 0051); nullable.
    wiki_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.wiki_revisions.id", ondelete="SET NULL"), nullable=True
    )
    # Whether a producer has stamped this note's note_analysis row — the API's
    # "analysis done" signal for the lifecycle chip. A correlated EXISTS (the
    # has_extracts pattern) so list/get serialization needs no second query.
    # Since R3 the row's usual author is the note CONVERSATION: `close_reading`
    # carries the title and tags and `clarify.settle_conversation` stamps them on
    # every pass ending that read the note, `waiting_on_owner` included — because
    # NO row is what makes this false forever, which is a permanently amber chip
    # and a re-run button polling an analyzed_at that never moves (CLAUDE.md #10).
    # `emr_parse` stamps it through `settle_note`.
    # A quiet tracker note is never analyzed, so it reads as done here: otherwise its
    # chip would say "analyzing…" for good.
    analyzed: Mapped[bool] = column_property(
        or_(
            select(NoteAnalysis.note_id).where(NoteAnalysis.note_id == id).exists(),
            func.coalesce(destination, "").in_(TRACKER_DESTINATIONS),
        )
    )

    # Ordered like `clarifications` below, and for the same reason: every reader of the
    # note walks this list in order. `analysis.converse.note_text` spends ONE shared
    # machine-read-text budget down it, so without an ORDER BY which document gets
    # truncated is whatever the planner returns — and a producer whose settle retracts
    # what a reading did not restate would then retract and re-assert across passes.
    # `created_at` alone does not settle it: several attachments posted in one request
    # share a server timestamp, so `id` breaks the tie into a total order.
    attachments: Mapped[list["Attachment"]] = relationship(
        lazy="selectin", order_by="(Attachment.created_at, Attachment.id)"
    )
    # Owner answers appended to this note (D6, migration 0193). Eager like
    # attachments because EVERY reader of the note's text needs them: the body a
    # reader sees is `compose_body(note.body, note.clarifications)`, never the raw
    # column. Ordered by seq so composition is deterministic.
    clarifications: Mapped[list["NoteClarification"]] = relationship(
        lazy="selectin", order_by="NoteClarification.seq"
    )


#: A block that pairs a question the agent ASKED with the owner's answer (D6, the only
#: shape migration 0193 had).
CLARIFICATION_ANSWER = "answer"
#: A block the owner wrote UNPROMPTED — his own words, no question (migration 0203, O16
#: option 1 of `docs/plans/AGENT_INGEST_REWRITE.md`, which calls it an addendum). Same
#: row, same composition, same chunking; what differs is that there is nothing to pair it
#: with, which is why `question` is nullable and `kind` says which shape a row is.
CLARIFICATION_ADDITION = "addition"


class NoteClarification(Base):
    """One appended, timestamped clarification block (D6, migrations 0193 and 0203).

    The note's `body` column stays exactly as its author wrote it — a clarification
    never rewrites it, and an owner body edit never destroys clarifications, because
    they are different rows. `jbrain.notes.compose.compose_body` joins them at read
    time, appending AFTER the body so the offsets into the note's text cannot shift —
    `app.chunks.char_start`/`char_end`, and the chunk-relative spans on
    `app.entity_mentions` built from them. `app.facts` has no span columns at all; it
    cites a chunk by id, which is `ingest.carryover`'s job to preserve.

    Immutable after insert: 0193 grants only `UPDATE (domain_code)`, for the domain
    carry when a note moves domain — and a trigger makes that carry mandatory, since
    the block's domain must equal its note's.
    """

    __tablename__ = "note_clarifications"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.notes.id", ondelete="CASCADE")
    )
    # DB-generated (GENERATED ALWAYS AS IDENTITY): a global sequence, so two answers
    # racing onto the same note still get a total order.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    #: `answer` or `addition` — which of the two block shapes this row is. Postgres ties
    #: it to `question` (0203's CHECK), so a reader may switch on it rather than infer
    #: the shape from a NULL.
    kind: Mapped[str] = mapped_column(Text, server_default=CLARIFICATION_ANSWER)
    #: NULL on an `addition`: nobody asked, so there is no question to pair (0203).
    question: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str] = mapped_column(Text)
    # The conversation the answer came from (D1); NULL once that session is purged.
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    # Duplicated from the note so the RLS policy needs no join (the 0002 attachment
    # idiom); `update_note` carries it on a domain move.
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AttachmentExtract(Base):
    """One vision-backend product for an attachment (migration 0010): OCR and
    caption are separate products (docs/reference/ANALYSIS.md "Attachments"). Ingest
    reads these as a pure cache; only the ocr_attachment job writes them, and
    re-OCR is delete + insert (the chunks pattern)."""

    __tablename__ = "attachment_extracts"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.attachments.id")
    )
    kind: Mapped[str] = mapped_column(Text)  # 'ocr' | 'caption' | 'transcript' | 'video_analysis'
    tool: Mapped[str] = mapped_column(Text)  # provider:model provenance
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Per-word transcript breakdown (migration 0081), transcript rows only:
    # [{"text", "start_ms", "end_ms", "confidence"}, ...] for the karaoke UI.
    # Display-only; the searchable chunks use `text`. NULL for ocr/caption.
    words: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    # Structured analyze_video result (migration 0083), video_analysis rows only:
    # {"duration_ms", "frames": [{"t_ms", "caption", "thumb_id"}, ...],
    #  "transcript": {"text", "words", "duration_ms"} | None}. `thumb_id` is a blob
    # sha256 (no URLs — invariant #9). Display-only; the summary in `text` chunks.
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    source_anchor: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Attachment(Base):
    __tablename__ = "attachments"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    note_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.notes.id"))
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    sha256: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Whether any vision extract exists — the API's OCR-status signal. A
    # correlated EXISTS so list/get serialization needs no second query.
    has_extracts: Mapped[bool] = column_property(
        select(AttachmentExtract.id).where(AttachmentExtract.attachment_id == id).exists()
    )
    # Whether a non-empty description (kind 'caption') exists — drives the
    # "text + description" chip without the client fetching extracts.
    has_description: Mapped[bool] = column_property(
        select(AttachmentExtract.id)
        .where(
            AttachmentExtract.attachment_id == id,
            AttachmentExtract.kind == "caption",
            AttachmentExtract.text != "",
        )
        .exists()
    )


class Chunk(Base):
    """Searchable slice of a note or attachment segment.

    The `tsv` (DB-generated) and `embedding` (pgvector, filled by Step 3 via
    SQL) columns are deliberately unmapped: the ORM never writes them, and
    mapping `embedding` would require a pgvector SQLAlchemy type this phase
    doesn't need.
    """

    __tablename__ = "chunks"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    note_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("app.notes.id"))
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app.attachments.id"), nullable=True
    )
    domain_code: Mapped[str] = mapped_column(Text, ForeignKey("app.domains.code"))
    granularity: Mapped[str] = mapped_column(Text)  # 'paragraph' | 'section'
    seq: Mapped[int] = mapped_column(Integer)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_kind: Mapped[str] = mapped_column(Text, default="note", server_default="note")
    source_anchor: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text)
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
