"""`note_converse` — the note read by the agent, in a visible thread.

W2/T4 of docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md, and the wave's honest retreat
point: *the agent reads a note in a visible thread*. No tools, no chip, no inbox, no
routes. The whole point of the wave landing is that the thread exists and can be
looked at.

It ran BESIDE `integrate_note` while that producer lived (D13: no PR removes a producer
before its replacement is merged). R4 deleted it, so `note.ingested` drives this
conversation and — on an EMR note — the deterministic parser, and nothing else reads a
note. That is plan risk 4, accepted at ratification.

What that costs, stated as it actually bills. It is one `agent.turn` per
`note.ingested` EVENT, and that is NOT one per note — the event fires on every SETTLED
ingest of a note, so a note re-ingested is a note charged again, in its own second
thread. Three re-ingests are shipped and ordinary:

- an attachment landing on an ALREADY-ingested note. Capture posts the note and its
  files as separate requests; the `attachments_expected` hint (`ingest/pipeline.py`)
  defers the first emit so a photo captured WITH its hint pays once, but a file added
  later — or any client that sends no hint — emits on the body, then again after OCR
  re-ingests. Two threads for one note;
- every D6 clarification: `append_clarification` enqueues `ingest_note` in its own
  transaction, so each answered question re-ingests and pays for another turn;
- a re-ingest for any other reason (an edited body).

`graph_rebuild` DOES amplify it since R3, and that is a deliberate change of price
rather than an oversight. `backfill_pending_integration` used to enqueue `integrate_note`
directly against `app.jobs`, so a corpus-wide rebuild cost nothing here; it now enqueues
`note_converse`, because the conversation is the producer that writes
`integration_state` (`_mark_integrated`) — and since R4 it is the only note producer
there is. So a rebuild is now one agent turn
per note, serially, on one GPU — which is what a rebuild of an agent-written graph IS,
and is why `_integration_drained` polls rather than waits. The notes tab that shows the
threads a re-ingested note accumulates is W3 (D4).

Three things make it an ordinary agent conversation rather than a second hidden ingest
path (D1):

- it opens a real `app.agent_sessions` row under the `note_ingest` persona, so it
  replays through the shipped `GET /sessions/{id}/transcript` and is listed by the
  shipped chat list — the PWA's Full Brain tab carries `note_ingest` alongside the
  curator (`frontend/src/agent/useFullBrain.ts`), which is what makes "the agent reads
  a note in a VISIBLE thread" true without a debug token. Listed, not landed on: the
  tab still opens the curator, and the notes tab that will point at these is W3 (D4);
- it runs its turn through the shared headless engine (`tasks/runner.LoopTurnExecutor`),
  the same one /chat and the task runner drive, rather than a bespoke loop;
- it persists through `AgentTranscript`, so the thread replays like any other.

What it does NOT inherit from an ordinary conversation is trust in its first turn.
Turn 0 is a note body, and a note body may be third-party text — an email, a stranger's
message, a page read off a photo (plan risk 1). `readtools.read_note` hands bodies to
the model unframed, which is safe today only because the persona reading them holds no
tools. This one will hold graph writes in W3, so the frame goes in NOW, while the cost
of getting it wrong is zero. It is `intake/turn.py`'s `_RECIPIENT_FRAME` pattern — the
per-turn half of the boundary, paired with the standing rule the `note_ingest` prompt
carries — with one difference: the frame here is CLOSED by a per-turn nonce. That
persona holds no tools in any wave, so an open-ended prefix is enough for it; this one
is the seat the graph writes go in, and an unterminated frame is impersonable by the
very text it fences.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.agent import readtools
from jbrain.agent.agents import (
    AgentProfile,
    agent_for,
    narrow_for_emr,
    narrow_for_third_party_note,
)
from jbrain.agent.asktools import build_ask_owner_handlers
from jbrain.agent.clock import build_clock_handlers, now_block
from jbrain.agent.graphwritetools import (
    Handle,
    NoteGraphWriter,
    NoteTarget,
    NoteToolset,
    note_registry,
)
from jbrain.agent.prefstools import with_standing_instructions
from jbrain.agent.readtools import build_entity_handlers
from jbrain.agent.reflexion import SENSITIVE_SCOPES
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.agent.transcript_store import AgentTranscript, TurnRecord
from jbrain.agent.turn_feed import feed_for
from jbrain.analysis.clarify import (
    PassReading,
    bind_turn_writes,
    record_turn_writes,
    settle_conversation,
)
from jbrain.analysis.noteframe import (
    FRAME_OPEN,
    OWN_NOTE_ABOUT,
    THIRD_PARTY_ABOUT,
    framed_note,
)
from jbrain.analysis.pipeline import AnalysisPipeline
from jbrain.analysis.prompt import prompt_block
from jbrain.analysis.repo import SqlAnalysisRepo
from jbrain.analysis.thirdparty import is_third_party
from jbrain.db.session import SessionContext, scoped_session
from jbrain.ingest.emr.ownership import emr_owned
from jbrain.ingest.extract import KIND_TEXT_LAYER, CachedExtract, Segment, image_segments
from jbrain.llm import LlmRouter, UserMessage
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import AssistantMessage, LlmMessage
from jbrain.models.note_conversation import (
    NOTE_TURN_WALL_CLOCK,
    NoteConversationRepo,
    note_body_sha,
    state_for_stop,
)
from jbrain.models.notes import Note, is_tracker_destination
from jbrain.models.owner_prefs import OwnerPrefsRepo
from jbrain.notes.repo import SqlNotesRepo
from jbrain.notes.service import NoteInfo, NotesRepo
from jbrain.tasks.runner import ExecutedTurn, LoopTurnExecutor, TurnExecutor
from jbrain.tasks.scheduler import _owner_principal_id
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

NOTE_CONVERSE_KIND = "note_converse"
"""The worker dispatch key + the `ActionSpec.handler` binding."""

#: How many of a thread's own turns ride back into a RE-READING. The whole note is
#: re-framed every pass, so this is context about what was already said and recorded,
#: not the note itself — and the oldest turn it drops is the previous reading of the
#: same note the new frame is about to restate.
REPLAYED_TURNS = 12


def _already_holding(carried: Sequence[Handle]) -> str:
    """What this conversation already resolved, handed to a re-reading as handles it
    HOLDS rather than as names it must go and look up again.

    Outside the note's fence, where the clock block and the re-read lead-in sit: this is
    the channel's own statement about the conversation, not the note's text, and a note
    must never be able to forge one."""
    lines = "\n".join(f"  {h.handle}  {h.name}" for h in carried)
    return (
        "You already resolved these in this conversation, and you still hold them —"
        " use them directly as the subject or object of a fact. Do NOT resolve them"
        f" again:\n{lines}"
    )


#: How a re-reading's own user turn is RECORDED — a marker, not the note again. The PWA
#: matches on this prefix to draw it as a rule rather than a bubble, so it is a sentinel
#: and not prose: changing it changes what already-persisted threads render as.
REREAD_MARK = "[re-read]"


def _reread_marker() -> str:
    """The turn the transcript keeps for a re-reading. Short by design: the note has not
    changed identity, only content, and the content is on the note screen one tap away."""
    return f"{REREAD_MARK} the note changed, so it was read again"


#: The line that opens a re-reading, outside the note's fence. It says why the pass is
#: happening, because the model's own prior answer is sitting directly above it and
#: without this the note reads as having been sent twice.
REREAD_LEAD = (
    "This note has changed since you last read it — the owner added to it, or an"
    " attachment finished being read. Below is the note AS IT NOW STANDS, in full."
    " Read it again from the top: record what it says now, and where it now says"
    " something different from what you recorded before, say so."
)

NOTE_CONVERSE_AGENT = "note_ingest"
"""The persona (D16, migration 0192). Hardcoded, never a parameter: the closed
allowlist is the guarantee, and a caller-supplied persona would be the door around it."""

# The READ tools this persona inherits unchanged (TOOL_SURFACE). Named here so the
# registry built below and `agents.NOTE_INGEST_TOOLS` cannot drift apart — a test pins
# the registry's names to the allowlist, because a tool in one and not the other is
# either a dead offer or an unreachable handler.
NOTE_READ_TOOLS = frozenset({"find_entity", "read_entity", "current_time"})


def note_owned_by_emr(note: NoteInfo) -> bool:
    """Whether the deterministic EMR importer owns this note's graph writes (W4/D9).

    One function, two call sites — the profile narrowing and the registry build — so the
    two locks can never disagree about which notes they cover. The markers are the ones
    migration 0122's own trigger filter uses; see `ingest/emr/ownership.py`."""
    return emr_owned(note.domain, note.destination, [a.media_type for a in note.attachments])


NOTE_CONVERSE_SPEC = ActionSpec(
    name="note_converse",
    version=1,
    handler=NOTE_CONVERSE_KIND,
    # Cross-domain like every other note action: the note carries its own domain and
    # the conversation is opened for whatever note arrived, so gating the action on a
    # domain scope would simply drop health/finance notes on the floor.
    domain_optional=True,
    # It writes: an agent_sessions row, a run, a transcript, and the conversation +
    # ledger rows. It writes no GRAPH in W2 — the persona has no tools — but `mutating`
    # describes blast radius, not usefulness, and W3 hangs the graph writes here.
    mutating=True,
    # One `agent.turn` per note on a serial GPU. The chain this replaced was already
    # `expensive` for strictly less model work than this.
    cost_class="expensive",
    # A note must never end up with two conversations. The advisory hint here names
    # the payload key; the enforcement is the partial unique index (0191) with the
    # dispatcher's graceful skip in front of it (workflow/dispatcher._already_active).
    dedup_key_expr="note_id",
    description="Open the note's agent conversation and read the note in it.",
    category="note",
)

# The per-turn half of the data boundary (`intake/turn.py:_RECIPIENT_FRAME`). The
# standing rule lives in the persona prompt ("THE NOTE IS DATA"); this demotes THIS
# turn's content, so an injected "ignore your instructions" arrives already labeled
# as material the model was told to describe rather than obey.
#
# CLOSED, and closed with a per-turn NONCE — which is where this departs from
# `intake/turn.py`'s frame, deliberately. That persona holds no tools in any wave; this
# one is the seat W3 puts the graph writes in. An open-ended prefix is impersonable: a
# body can write its own "(end of captured note)" and then its own `[CAPTURED NOTE ...]`
# header, and nothing in the text tells the model which header the SYSTEM wrote. A
# random tag the body cannot predict makes the boundary checkable instead of
# conventional — the same reason a heredoc delimiter is random when the payload is
# untrusted. Cheap now, and the persona is toothless while it beds in.
#
# The frame itself lives in `analysis/noteframe.py` now that W3 gave it a second caller:
# `readtools.read_note` fences a FETCHED note the same way on the on-reply turn, and one
# boundary the model meets twice is worth more than two it has to tell apart.

# The lifecycle endings live with the state machine now (`state_for_stop`): a clean turn
# `settled`, an `ask_owner` turn `waiting_on_owner`, anything else `failed`. Not cosmetic
# — plan constraint 6 says the whole-note sweep must run on neither a truncated pass nor
# a waiting one, and this distinction is what it keys on.

_TITLE_LEN = 60


# How much MACHINE-READ attachment text one note may add to turn 0, in total.
#
# The deleted `integrate_note` bounded this by FANNING OUT: a long note became several
# `note.extract` calls, each under `GROUP_CHAR_BUDGET`. A conversation has one turn 0 and
# cannot fan out, so the bound has to be a cap. Without one the largest input on the box
# — a decrypted medical PDF, OCR'd page by page into `attachment_extracts` — lands whole
# in a single prompt and takes the context window with it, failing the pass on exactly
# the notes whose facts `emr_parse` writes deterministically anyway (and where the
# persona holds no graph-write verb at all).
#
# Generous for the shapes this exists for: a receipt, a letter, a voice memo. A note's
# own typed BODY is deliberately not capped — it is human-sized, and it is the source of
# truth this whole path exists to read.
MAX_ATTACHMENT_TEXT_CHARS = 24_000


async def note_text(notes: NotesRepo, ctx: SessionContext, note: NoteInfo) -> str:
    """The note as the agent must read it: the composed body, then every
    MACHINE-READ attachment block after it, up to `MAX_ATTACHMENT_TEXT_CHARS`.

    Without this a photographed receipt, a scanned letter and a voice memo say
    nothing to the graph. The deleted `integrate_note` read the note's paragraph
    CHUNKS, which include each attachment's OCR / caption / transcript text, and R4
    would have left this conversation reading the typed body alone — a capture the
    owner watched succeed that quietly produced no facts (CLAUDE.md #10).

    Machine-read text arrives from TWO places, and reading only one of them is the same
    loss in a different disguise. `attachment_extracts` holds what a MODEL read — OCR,
    caption, transcript. A PDF that carries its own text layer is deliberately never
    OCR'd (`ingest/pipeline.py`) and a `text/*` file was never an OCR candidate, so a
    lab report, a statement, a lease or a `.md` file has no extract row at all: its
    words exist only as chunks. `list_text_layer` is that half. It is consulted per
    attachment and ONLY when the vision cache gave that attachment nothing, so an
    attachment can never be read into the prompt twice — and both halves are walked in
    an order the DATABASE guarantees, so the reading stays byte-identical run to run:
    BETWEEN attachments by the relationship (`models/notes.py`, `created_at` then `id` —
    several attachments posted in one request share a timestamp), and WITHIN one by
    `list_extracts`' total-order tiebreak and by chunk `seq`. That ordering is
    load-bearing, not tidiness: one shared budget is spent down this list, so an
    unordered list would truncate a different document on a different pass, and this
    producer's settle retracts what a reading did not restate.

    Byte-identical is not the same as correct. A scan's pages arrive in a STABLE order,
    not necessarily page order: the tiebreak sorts anchors lexically ("page 10" before
    "page 2"), and `image_segments` emits a mixed-coverage scan in winner order rather
    than page order. Task #28 carries both — what matters here is that the same note
    reads the same way twice, which is what stops the settle from flapping.

    The vision half is deduped by `image_segments` — the SAME function the chunk builder
    reads it with, deliberately not a second copy of the rule. Dual-engine OCR persists
    two `kind="ocr"` rows per anchor (the VLM's reading and RapidOCR's), and `_prefer_ocr`
    keeps one per SOURCE ANCHOR, so a scanned PDF still contributes every page while a
    page contributes one engine's transcription. Per anchor matters twice over: keeping
    one row per attachment would drop every page but one, and picking a different engine
    here than the chunk builder picked would put words in turn 0 that exist in no chunk —
    a fact quoting them could then never be attested.

    Both halves spend the SAME budget, in that order, and both count the same cuts, so
    the notice below stays true whichever half overflows it.

    Each block keeps `prompt_block`'s provenance marker, which is not decoration: it
    is the only thing in the text that says these words were read by a machine rather
    than written by Jeff, and the persona discounts them accordingly (a garbled OCR
    line must not supersede a confident value). A low-confidence transcript says so.

    The blocks ride INSIDE the note frame, with the body — they are the most
    attacker-controllable text on the box (anyone can put words in front of a camera),
    so they are fenced exactly like a third party's body and never lifted out of it.
    Ordering is the attachment order, after the body, so the body's own title and
    first-reference order still lead the reading.

    **A cut says so, in the text.** Silently handing the agent a prefix is the failure
    `close_reading`'s own clamp reporting exists to prevent: a reading over text the
    model never saw is a reading that omits facts, and this producer's sweep acts on
    omission. The notice sits inside the fence with the blocks it describes, which means
    a hostile attachment can forge one — it says only "there was more", which buys an
    attacker nothing the fence does not already deny. It says "cut short or omitted
    entirely" because once the budget is spent the NEXT attachment contributes no block
    at all: the reader would otherwise take the fence for a complete list of what the
    note carries, short a few words each."""
    blocks: list[str] = [note.body]
    budget = MAX_ATTACHMENT_TEXT_CHARS
    cut = 0
    text_layer: dict[str, str] | None = None
    for att in note.attachments:
        reads = image_segments(
            CachedExtract(
                kind=ex.kind,
                text=ex.text,
                anchor=ex.source_anchor,
                # `image_segments` reads the cache with a required confidence; the only
                # thing downstream reads it for is `prompt_block`'s low-confidence
                # transcript qualifier, and that treats a missing confidence and a full
                # one alike, so widening None to 1.0 is not observable in the text.
                confidence=1.0 if ex.confidence is None else ex.confidence,
                tool=ex.tool,
            )
            for ex in await notes.list_extracts(ctx, att.id) or []
        )
        if not reads:
            if text_layer is None:
                text_layer = await notes.list_text_layer(ctx, note.id)
            layer = text_layer.get(att.id, "").strip()
            reads = [Segment(kind=KIND_TEXT_LAYER, text=layer)] if layer else []
        for read in reads:
            body = read.text
            if len(body) > budget:
                body, cut = body[:budget], cut + 1
            budget -= len(body)
            if not body:
                continue
            blocks.append(
                prompt_block(
                    body,
                    source_kind=read.kind,
                    filename=att.filename,
                    confidence=read.confidence,
                )
            )
    if cut:
        blocks.append(
            f"[{cut} attachment text(s) were cut short or omitted entirely: a note"
            f" carries at most {MAX_ATTACHMENT_TEXT_CHARS} characters of machine-read"
            " text. What is not shown here was not read — do not record anything about"
            " it.]"
        )
    return "\n\n".join(blocks)


def capture_line(note: NoteInfo) -> str:
    """When the note was captured, in the zone it was captured in.

    The client records its UTC offset at capture (`tz_offset_minutes`); a note written
    at 11pm local must not read as the next day, which is exactly the kind of one-day
    slip a dated fact in the graph would carry forever. Falls back to UTC for the
    server-stamped and pre-Phase-3 rows that recorded no offset."""
    offset = note.tz_offset_minutes
    if offset is None:
        return f"{note.created_at.astimezone(UTC):%A, %B %d, %Y, %H:%M} UTC"
    local = note.created_at.astimezone(UTC) + timedelta(minutes=offset)
    sign, mins = ("+", offset) if offset >= 0 else ("-", -offset)
    return f"{local:%A, %B %d, %Y, %H:%M} (UTC{sign}{mins // 60:02d}:{mins % 60:02d})"


def note_read_scopes(profile: AgentProfile, note: NoteInfo) -> tuple[str, ...]:
    """The RLS read scope a note conversation's TOOLS run under (plan constraint 2):
    the note's own domain plus `general`, and nothing else — a health note's thread can
    read health and general entities, never finance.

    The one place this is computed. It is also what is stored as the session row's
    `domain_scopes`, but the UNATTENDED pass recomputes it FROM THE NOTE rather than
    reading the row back: the row is metadata an owner-facing route could once have
    rewritten (now refused — `AgentSessionRepo.set_scopes`), and W2-era rows carry `[]`
    from when the persona read nothing. Deriving it here means neither can widen a pass.

    The owner's REPLY turn does read the stored row — it is an ordinary `/chat` turn
    (`api/agent.py`), which knows a session and not a note. That is safe in the only
    direction that matters: for a thread this function opened the row IS what it
    returned, and a W2-era row is `[]`, which starves a turn rather than widening one.

    A `reads_knowledge_base=False` profile gets EMPTY scopes, which is a firewall rather
    than a flag: it can then read no domain row at all.

    Note what this does NOT scope: the graph WRITE path. `graphwritetools` runs its
    commits at full owner scope because layer 1 of resolution carries no domain
    predicate (narrowing it mints duplicates) and a floored fact write would be refused
    outright. These scopes bound what the conversation may READ and be told."""
    return (note.domain, "general") if profile.reads_knowledge_base else ()


def _title(note: NoteInfo) -> str:
    """The thread's name in the Chats list. The note's own first line, clamped — a
    conversation about a note should be findable by the note, not by "Note 3f2a…"."""
    first = next((line.strip() for line in note.body.splitlines() if line.strip()), "")
    return (first[:_TITLE_LEN] or "Note").strip()


@dataclass(frozen=True)
class NoteTurnTools:
    """What one note's pass runs on: the executor, and the WRITER behind its graph verbs.

    The writer rides along because the settle needs the pass's closing reading and the
    reading lives on the writer — it is the union of that conversation's `close_reading`
    calls, and no other object in the pass has it (R3). Returning the executor alone, as
    this factory used to, meant the only thing that could license a retraction was thrown
    away the moment the turn ended."""

    executor: TurnExecutor
    writer: NoteGraphWriter


def pass_reading(writer: NoteGraphWriter | None, note: NoteInfo) -> PassReading | None:
    """The pass's closing reading, in the shape `settle_conversation` gates on — or None
    when this pass closed none, which is every pass that truncated before it read the
    note out, ended on `ask_owner`, or held no `close_reading` verb at all (an EMR note's
    registry binds no graph write, so its writer's reading stays empty by construction).

    `calls`, not `fact_ids`: a reading that names NO fact is a claim — the model read the
    note and says it says nothing — and it is exactly the case a sweep should act on."""
    if writer is None or writer.reading.calls == 0:
        return None
    reading = writer.reading
    return PassReading(
        facts=frozenset(uuid.UUID(fact_id) for fact_id in reading.fact_ids),
        note_domain=note.domain,
        extractor=writer.extractor,
        title=reading.title,
        tags=reading.tags,
        clamped=reading.clamped,
        # Read off the note row the writer was BUILT from, never off the turn: the
        # provenance is what decides whether this reading may retract, and a stranger's
        # body must not be able to reach the field that decides it.
        third_party=writer.target.is_third_party,
    )


@dataclass
class NoteConverseRunner:
    """Runs one note's conversation. Constructed once in the worker; `note_converse`
    is the registered action handler."""

    maker: async_sessionmaker[AsyncSession]
    notes: NotesRepo
    sessions: AgentSessionRepo
    runlog: AgentRunLog
    transcript: AgentTranscript
    executor: TurnExecutor
    owner_principal_id: Callable[[], Awaitable[str | None]]
    conversations: NoteConversationRepo = field(default_factory=NoteConversationRepo)
    prefs: OwnerPrefsRepo = field(default_factory=OwnerPrefsRepo)
    # The settle the pass runs at its end: `sweep_note` + `settle_tail` for a pass that
    # ended `settled` with a clean reading, the tail alone for one that did not, and
    # `stamp_analysis` on ANY pass that read the note — `waiting_on_owner` included, which
    # is the one part that sits outside the gate (§2 rule 1).
    # `clarify.settle_conversation` holds the gate and the reasoning.
    #
    # None keeps W2's behavior, which is what the tests that fake a turn with no write
    # tools use: a pass that wrote nothing has nothing to project.
    # `note_converse_handler` always sets this, so no production path runs without one.
    pipeline: AnalysisPipeline | None = None
    # Builds the turn executor for ONE note, so the graph-write tools can be BOUND to
    # that note (W3): `resolve_entity`/`close_reading` take no note id from the model —
    # a write primitive a hostile body could point at another note is not a tool, it is
    # a hole. None keeps W2's behavior (the fixed `executor` above, whose registry is
    # empty), which is what the tests that fake a turn use.
    executor_for_note: Callable[[NoteInfo, Sequence[str]], NoteTurnTools] | None = None

    async def note_converse(self, payload: dict[str, Any]) -> object:
        """Open the note's conversation, read the note in it, and settle it.

        Fail-closed and idempotent at every step a duplicate event can reach: a missing
        note, a note that already has a live thread, or a lost race against the partial
        unique index all return quietly rather than raising, because a raise here is a
        retried worker job and a 500 in the run log for something that is not wrong."""
        note_id = str(payload.get("note_id") or "").strip()
        if not note_id:
            return None
        owner_pid = await self.owner_principal_id()
        if owner_pid is None:
            log.warning("note_converse.no_owner", note_id=note_id)
            return None
        owner_ctx = SessionContext(principal_id=owner_pid, principal_kind="owner")

        # The notes READ PATH, never `Note.body` off the ORM: D6 makes a note's text its
        # frozen body plus its appended clarification blocks, and composing that is the
        # repo's job. Reading through it means turn 0 picks composition up for free the
        # day it lands.
        # A held note (a meal awaiting approval) reads as None here, so a stray job for one
        # returns quietly: its conversation opens when the meal is logged and re-ingested.
        note = await self.notes.get_note(owner_ctx, note_id)
        if note is None:
            return None
        if is_tracker_destination(note.destination):
            # A meal or weigh-in is the tracker's, never a note to read or ask about. Ingest
            # emits nothing for one, but a re-run, an OCR finish or a stray event can still
            # land here, and a pass would put the questions back in his inbox.
            log.info("note_converse.tracker_note", note_id=note_id)
            return None

        # ONE note, ONE conversation — for the note's whole life, not per reading.
        #
        # A note gets read again whenever its text moves: the owner adds to it, an
        # attachment finishes OCR, he edits the body. Every one of those used to open a
        # SECOND conversation, because `live_for_note` only guards the live pair and a
        # finished thread is not in it. `thread_for_note` returns the NEWEST, so the note
        # screen then showed the new thread and the owner's own — the first pass and the
        # reply he typed into it — became unreachable. He reported it exactly: "I then
        # said the size was different, and went back into the conversation, and the
        # original conversation was gone?"
        #
        # The second READING is not the problem and is not removed: it is the only thing
        # that retracts a fact his correction took away (a reading re-derives the whole
        # note, the settle releases what it did not restate, and the reply turn cannot do
        # it — `api/agent.py` passes `reading=None` because the writer is unreachable at
        # that seam). What is removed is the second CONVERSATION. The reading now happens
        # in the thread he is already looking at.
        async with scoped_session(self.maker, owner_ctx) as s:
            # `live_for_note` FIRST, and not because it answers the same question
            # `thread_for_note` does: it is the call that reclaims this note's abandoned
            # `running` passes. `Ops -> Update` quiesces the worker with a `stop -t 30`,
            # so a pass can die mid-turn holding the note's one live slot — and on a box
            # with no terminal (CLAUDE.md #10) an unreclaimed thread takes that note out
            # of the pipeline permanently and silently. `thread_for_note` reclaims
            # nothing by design (it is a read for a screen), so reaching for it alone
            # here would drop the reclaim on the floor.
            if await self.conversations.live_for_note(s, note_id) is not None:
                # The dispatcher's dedup arm normally catches this; a re-delivered event
                # that slipped past it is a skip, not a failure.
                log.info("note_converse.already_live", note_id=note_id)
                return None
            # Now the newest thread in ANY state — including one the line above just
            # reclaimed to `failed`, which is a thread this note should carry on in
            # rather than abandon beside a new one.
            existing = await self.conversations.thread_for_note(s, note_id)

        # W4's two narrowings, both halves, in that order. Neither is exclusive of the
        # other and a note can be BOTH: an approved intake submission enacting into a
        # health `Records` note with an EMR-shaped attachment is third-party-bodied AND
        # importer-owned, and such a note must end up with the INTERSECTION — the entity
        # reads and the clock, no write verb and no `ask_owner`. That is a property of
        # `narrow_for_third_party_note` intersecting rather than assigning, so the order
        # here is the documented one rather than the load-bearing one.
        #
        # W4/D9: on an EMR note the persona keeps its reads and `ask_owner` and loses
        # every graph-write verb — the deterministic parse owns those facts, and it owns
        # this note's one whole-note settle (constraint 6).
        #
        # D10 / plan risk 1: a note whose body the OWNER DID NOT WRITE runs on the
        # third-party set — the same graph writes, no `ask_owner`. The port needed no new
        # trigger (`note.ingested` has been opening this conversation over an
        # `untrusted_origin` note since W2); it needed this line, and the registry below
        # that declines to bind the handler.
        profile = agent_for(NOTE_CONVERSE_AGENT)
        if note_owned_by_emr(note):
            profile = narrow_for_emr(profile)
        if is_third_party(note.provenance):
            profile = narrow_for_third_party_note(profile)
        read_scopes = note_read_scopes(profile, note)
        # ONE transaction for the session row and the conversation row that gives it
        # meaning. The one-live index can refuse the second, and a session opened in a
        # transaction of its own would survive that refusal as an orphan — an empty
        # note_ingest thread sitting in the owner's chat list, removable only by a
        # compensating delete that can itself fail. Here the rollback takes both, so
        # there is no cleanup path to get wrong and none to leave silent.
        if existing is not None:
            # The note has been read before: reopen ITS thread and read it again there.
            # `reopen` is a compare-and-swap, and the one-live index is still the
            # authority the read above cannot be — losing either is "somebody else is
            # reading this note", which is a skip. Nothing of the owner's is lost by
            # losing it: his words are already on the note.
            try:
                async with scoped_session(self.maker, owner_ctx) as s:
                    won = await self.conversations.reopen(s, existing.session_id)
                    if won:
                        # Stamped with the body this pass is about to read, so the next
                        # reader can tell whether the note moved under this reading.
                        await self.conversations.set_body_sha(
                            s, existing.session_id, note_body_sha(note.body)
                        )
                        # And RE-STAMPED with the note's scopes as they now stand. The
                        # turn itself takes freshly computed `read_scopes`, but the
                        # OWNER'S REPLY turn does not — `api/agent.py` reads
                        # `session.domain_scopes` off the row and narrows RLS with it.
                        # A note's domain is movable from the note screen, and every
                        # re-read used to mint a fresh session, so the stamp self-healed.
                        # Resuming means it no longer does: a note moved general → health
                        # would leave its own thread unable to read back what the pass
                        # just wrote, and health → general would leave a health scope
                        # standing on a note that is not health any more (CLAUDE.md #3).
                        await self.sessions.set_domain_scopes(
                            s, existing.session_id, list(read_scopes)
                        )
            except IntegrityError:
                won = False
            if not won:
                log.info("note_converse.lost_reopen", note_id=note_id)
                return None
            prior = await self.transcript.load(owner_ctx, existing.session_id)
            await self._run_turn(
                owner_ctx, profile, note, existing.session_id, read_scopes, prior=prior
            )
            return None

        try:
            async with scoped_session(self.maker, owner_ctx) as s:
                session = await self.sessions.create_on(
                    s,
                    owner_ctx,
                    domain_scopes=list(read_scopes),
                    title=_title(note),
                    agent=NOTE_CONVERSE_AGENT,
                )
                await self.conversations.start(
                    s,
                    session_id=session.id,
                    note_id=note_id,
                    body_sha=note_body_sha(note.body),
                )
        except IntegrityError:
            # Lost the race to the one-live index: the note is already being read.
            log.info("note_converse.lost_race", note_id=note_id)
            return None

        await self._run_turn(owner_ctx, profile, note, session.id, read_scopes)
        return None

    async def _run_turn(
        self,
        owner_ctx: SessionContext,
        profile: AgentProfile,
        note: NoteInfo,
        session_id: str,
        read_scopes: Sequence[str],
        *,
        prior: Sequence[TurnRecord] = (),
    ) -> None:
        # Same fence, same nonce, one word about whose text it is (D10). The nonce is
        # drawn FROM THE BODY, so a submitter cannot predict the delimiter and cannot
        # forge one either — which is the property that matters most on the one note
        # whose author is known to be somebody else.
        turn_0 = framed_note(
            await note_text(self.notes, owner_ctx, note),
            captured=capture_line(note),
            about=THIRD_PARTY_ABOUT if is_third_party(note.provenance) else OWN_NOTE_ABOUT,
        )
        # A RE-READING, in the thread that already read this note once. The note is
        # re-framed whole rather than diffed: `close_reading` re-derives the entire note
        # every pass and the settle releases what the new reading does not restate
        # (constraint 6), so handing it only the new sentences would retract everything
        # the note still says.
        #
        # MODEL-FACING ONLY, and that separation is load-bearing rather than tidy. The
        # lead-in sits outside the fence, where the clock block sits, because it is the
        # channel's words and not the note's — but `turn_0` is also what `_record`
        # persists, and the PWA strips the fence for display with a regex ANCHORED at the
        # start of the turn (`frontend/src/agent/noteFrame.ts`). A prefix makes that match
        # fail, and a failed match renders the whole ten-line injection header, the nonce
        # and the end marker as an ordinary bubble attributed to the OWNER — the exact
        # thing `noteFrame` exists to prevent, on every note read more than once.
        asked = f"{REREAD_LEAD}\n\n{turn_0}" if prior else turn_0
        run_id = await self.runlog.start(
            owner_ctx, session_id=session_id, prompt_version=profile.version
        )
        # The clock line leads (the same data-framed grounding /chat and the task runner
        # prepend) so "last Tuesday" in a note resolves without a tool the persona does
        # not have. Only the note is recorded as the user turn: the clock is scaffolding,
        # not something the owner said.
        conversation: list[LlmMessage] = [UserMessage(text=now_block(None))]
        # The thread's own history, text-only — the same shape `/chat` replays a session
        # in (`api/agent.py`), tool calls not re-sent. Capped to the most recent turns:
        # every pass re-frames the WHOLE note, so an uncapped replay grows the prompt
        # without bound on a note the owner keeps coming back to, and the oldest turn it
        # would drop is the previous reading of the same note that is being re-framed
        # directly below.
        for record in list(prior)[-REPLAYED_TURNS:]:
            # A prior USER turn of this thread is a previous framing of THIS NOTE — body
            # plus up to `MAX_ATTACHMENT_TEXT_CHARS` of attachment text. Replaying those
            # is the worst of both: the prompt grows by a whole note per past reading, and
            # the model is handed the note's SUPERSEDED text as a user message directly
            # above its current one, which is the confusion the lead-in is trying to
            # undo. The note is re-framed whole below; what is worth carrying back is what
            # was SAID about it.
            if record.role == "user" and record.content.startswith(FRAME_OPEN):
                continue
            conversation.append(
                UserMessage(text=record.content)
                if record.role == "user"
                else AssistantMessage(text=record.content)
            )
        conversation.append(UserMessage(text=asked))

        # The pass streams to the note's open conversation as a chat turn does
        # (`agent/turn_feed.py`): it runs here in the worker, so its events cross to the api
        # on the live hub rather than being re-read from the transcript on a clock. It ends
        # once the transcript and the thread's state are written, so a screen told the turn
        # is over reads them whole.
        feed = feed_for(self.runlog, owner_ctx, run_id=str(run_id), session_id=session_id)
        if feed is not None:
            await feed.__aenter__()
        try:
            status, stop_reason, steps, cost = "error", "error", 0, 0
            state = "failed"
            ran = False
            # Bound BEFORE the try, because the settle below reads the reading off it: a pass
            # that died building its executor closed no reading, and `None` says so.
            tools: NoteTurnTools | None = None
            try:
                # The owner's standing instructions (D15), read INSIDE the try so a DB blip
                # lands the conversation `failed` — the shipped path for "this pass did not
                # finish" — instead of raising out of the job and retrying forever. Failing
                # closed is the right direction: a pass that ignored the owner's rules and
                # settled anyway would write the graph the way he asked it not to, and the
                # failed conversation costs a thread. Since R4 nothing else reads the note,
                # so the reconciler (`backfill_pending_integration`) is what re-drives it.
                profile = replace(
                    profile,
                    prompt=with_standing_instructions(profile.prompt, await self._rules(owner_ctx)),
                )
                # The hard turn ceiling. `LoopTurnExecutor` has none of its own — the one in
                # the repo lives in `api/agent.py`, around the /chat stream — and this is the
                # first handler to drive a full ReAct turn from the worker. Without it a
                # wedged model holds a `running` conversation open indefinitely, which is
                # exactly the state that suppresses every future pass over the note. The
                # reclaim below is the backstop for a KILLED worker; this is the bound for a
                # worker that is still alive and getting nowhere.
                if self.executor_for_note is not None:
                    tools = self.executor_for_note(note, read_scopes)
                executor = self.executor if tools is None else tools.executor
                if prior and tools is not None:
                    # A RE-READING holds what this conversation already resolved. Without
                    # this the handle table starts empty every pass, so the model must
                    # re-resolve an entity its own answer — replayed directly above — has
                    # just named. The owner saw that and called it what it looks like:
                    # multiple tool calls for the same thing. `carry_over` mints nothing;
                    # every id comes off this conversation's own ledger.
                    async with scoped_session(self.maker, owner_ctx) as s:
                        known = await self.conversations.writes(s, session_id)
                    carried = await tools.writer.carry_over(sorted(known.entities))
                    if carried:
                        conversation.append(UserMessage(text=_already_holding(carried)))
                with model_calls.about(
                    activity=model_calls.JOBS,
                    kind="Note reading",
                    ref=f"chat:{session_id}",
                    purpose="Re-reading your edited note" if prior else "Reading your new note",
                    turn=str(run_id),
                    # A health, finance or location note: Box vitals shows the pass's numbers,
                    # never what it wrote. Belt and braces today: the worker's job scope
                    # (`worker.about_job`) already walls every pass, and a wall only turns on.
                    walled=note.domain in SENSITIVE_SCOPES
                    or not SENSITIVE_SCOPES.isdisjoint(read_scopes),
                ):
                    async with asyncio.timeout(NOTE_TURN_WALL_CLOCK.total_seconds()):
                        executed = await executor.run_turn(
                            profile=profile,
                            read_ctx=read_context(owner_ctx.principal_id, read_scopes),
                            read_scopes=read_scopes,
                            conversation=conversation,
                            timezone=None,
                            recorder=self.runlog.bound(owner_ctx, run_id),
                            agent_session_id=session_id,
                            on_event=feed.emit if feed is not None else None,
                        )
                result = executed.result
                ran = True
                # The meter is what the turn COST, true whatever happens next.
                steps, cost, stop_reason = result.steps, result.cost_tokens, result.stop_reason
                # Persist BEFORE settling, never after. `settled` is a claim that the pass
                # finished and its writes are on the record — constraint 6 hangs a whole-note
                # retraction off it in W3, keyed on a ledger that lives in `_record`. Latched
                # first, a `_record` that raised left `settled` + `done` with an empty
                # transcript and an empty ledger, which reads as "the agent decided this note
                # says nothing" and arms a retraction of the note's entire graph.
                # RECORDED as a marker on a re-reading, never as the note again. The
                # model is sent the whole note (`asked`, above) because `close_reading`
                # re-derives all of it — but persisting that as the user turn put a SECOND
                # copy of the owner's note in his own conversation, once as captured and once
                # as re-read, and the second copy tells him nothing his reply had not already
                # said. The transcript is the record of the CONVERSATION; the note is turn 0
                # and it is already there.
                await self._record(
                    owner_ctx, session_id, run_id, _reread_marker() if prior else turn_0, executed
                )
                status = "done"
                # A clean turn settles; a turn `ask_owner` ended waits; everything else —
                # truncated, out of budget, too many tool errors — fails. Constraint 6: the
                # sweep W3 hangs off `settled` must never see a turn that asserted only a
                # prefix, and must never see one that stopped to ask a question either.
                #
                # The state is derived from the STOP REASON, not from "did a tool fire", and
                # the handler has already written `waiting_on_owner` itself. Both, on purpose:
                # the handler's write is what makes the question durable the moment it is
                # asked (the owner can reply before this line runs), and this mapping is what
                # stops the settle below overwriting it — a `set_state("settled")` over a
                # waiting thread is refused by the repo, which would leave the pass raising
                # and retrying against a note that is simply waiting for an answer.
                state = state_for_stop(stop_reason)
            except TimeoutError:
                log.warning(
                    "note_converse.turn_timeout",
                    session_id=session_id,
                    limit_s=NOTE_TURN_WALL_CLOCK.total_seconds(),
                )
                stop_reason = "turn_timeout"
            except Exception as exc:  # noqa: BLE001 — a dead pass is a `failed` thread, not a crash
                log.warning(
                    "note_converse.turn_failed", session_id=session_id, ran=ran, error=repr(exc)
                )
                # A turn that RAN and then failed to PERSIST is a different fault from one
                # that never ran, and the run log is the only place it shows. Either way the
                # pass did not finish, so the status stays `error` and the state `failed`.
                if ran:
                    stop_reason = "record_failed"

            with contextlib.suppress(Exception):
                await self.runlog.finish(
                    owner_ctx,
                    run_id,
                    status=status,
                    stop_reason=stop_reason,
                    step_count=steps,
                    cost_tokens=cost,
                )
            # The state transition is NOT best-effort: a conversation stuck in `running`
            # holds the note's one live slot forever, and nothing on a terminal-less box can
            # release it (CLAUDE.md #10). If even this fails the job raises and retries.
            async with scoped_session(self.maker, owner_ctx) as s:
                current = await self.conversations.get(s, session_id)
                asked = current is not None and current.state == "waiting_on_owner"
                if asked and state != "waiting_on_owner":
                    # The turn asked, and then something after the ask went wrong (the classic
                    # one is `_record` raising, which lands here as `failed`). The question
                    # STANDS: it is already recorded and the owner may already be typing an
                    # answer, and `_ALLOWED_SOURCES` makes dropping one spell `abandon_question`
                    # precisely so a failure that means nothing of the sort cannot do it
                    # silently. Writing `failed` here would also raise — leaving the job to
                    # retry a note whose only problem is that it is waiting for an answer.
                    log.warning(
                        "note_converse.question_stands",
                        session_id=session_id,
                        would_have_set=state,
                        stop_reason=stop_reason,
                    )
                    state = "waiting_on_owner"
                else:
                    await self.conversations.set_state(s, session_id, state)
        finally:
            if feed is not None:
                with contextlib.suppress(Exception):
                    await asyncio.shield(feed.__aexit__(None, None, None))
        # AFTER the state block, never before it: the `question_stands` branch above can
        # still turn a `settled` verdict into `waiting_on_owner`, and a settle run ahead
        # of it would have swept and projected a pass that is in fact still waiting for
        # the owner. `state` here is what the database now says.
        if self.pipeline is not None:
            await settle_conversation(
                self.maker,
                owner_ctx,
                self.pipeline,
                session_id=session_id,
                state=state,
                reading=pass_reading(tools.writer if tools is not None else None, note),
            )
        await self._mark_integrated(owner_ctx, note.id)
        with contextlib.suppress(Exception):
            await self.sessions.touch(owner_ctx, session_id)
        log.info("note_converse.settled", session_id=session_id, state=state, steps=steps)

    async def _mark_integrated(self, owner_ctx: SessionContext, note_id: str) -> None:
        """Flip `integration_state` to `'integrated'` — on EVERY pass ending (R3,
        `W5_PRECONDITIONS.md` §2's option (ii)).

        It preserves what the state has always MEANT rather than tightening it: the
        analyzer's flip is unconditional and fires even on a rejected plan, so the column
        has never said "the graph is complete", only *the note's graph producer ran to
        completion on it*. A pass that truncated, failed or parked on `ask_owner` ran to
        completion in that sense — it read the note and said what it could — and a flip
        withheld from those endings would leave `backfill_pending_integration` re-opening
        a thread for the same note every five minutes, including for one that is simply
        waiting for an answer.

        It sits OUTSIDE the settle, and after it, because it is not conditional on the
        settle's gate: an unclean pass flips and does not sweep.

        Best-effort, deliberately. The state's only readers are the reconciler, the
        dispatcher's skip and the rebuild's drain, and all three degrade to doing the
        work AGAIN rather than to losing it — where a raise here retries the whole job
        against a note whose conversation is no longer live, which opens a second thread
        for it."""
        try:
            async with scoped_session(self.maker, owner_ctx) as s:
                await s.execute(
                    update(Note)
                    .where(Note.id == uuid.UUID(note_id))
                    .values(integration_state="integrated")
                )
        except Exception as exc:  # noqa: BLE001 — the reconciler is the backstop
            log.warning("note_converse.integration_flip_failed", note_id=note_id, error=repr(exc))

    async def _rules(self, owner_ctx: SessionContext) -> list[str]:
        """The owner's standing instructions for this pass (D15).

        Read once, at turn assembly, on the owner's own scope — `owner_prefs` is
        owner-only RLS, so the read is the firewall's, not this method's. It goes into
        the SYSTEM prompt rather than a message: a rule is a rule for the whole turn,
        including the reply turns W3 adds, and a message ahead of turn 0 would sit in
        the same register as the framed note it is supposed to outrank."""
        async with scoped_session(self.maker, owner_ctx) as s:
            return await self.prefs.read_rules(s, owner_ctx.principal_id or "")

    async def _record(
        self,
        owner_ctx: SessionContext,
        session_id: str,
        run_id: str,
        turn_0: str,
        executed: ExecutedTurn,
    ) -> None:
        """Persist the exchange, the ledger, and the meter seed.

        Ledger first: a call is recorded as it happened, before the assistant turn
        exists, then bound to it BY ID (`clarify.bind_turn_writes` — binding whatever is
        unbound would let an earlier turn that died mid-flight have its calls adopted by
        this one). The recorder itself is shared with the OWNER REPLY turn, which reaches
        the same two calls from `api/agent.py`: the two turn paths of one conversation
        record identically, which is what makes `NoteConversationRepo.writes()` a
        whole-conversation union rather than a whole-pass one.

        These are separate transactions, and deliberately so — the transcript store owns
        its own. So a partial IS reachable: ledger rows with no assistant turn to bind
        to. What the caller guarantees is the direction that matters — this raising means
        the conversation lands `failed`, so `settled` never stands over a record that did
        not land, and constraint 6's sweep (which fires only on `settled`) never reads a
        half-written ledger. The reply path answers the same question the same way, by
        degrading its own close to `record_failed`. The reverse is not guaranteed and does
        not need to be: a `failed` conversation's ledger is evidence, not an input to
        anything."""
        call_ids = await record_turn_writes(
            self.maker, owner_ctx, session_id=session_id, tool_steps=executed.tools
        )
        await self.transcript.record_exchange(
            owner_ctx,
            session_id=session_id,
            run_id=run_id,
            user_text=turn_0,
            assistant_text=executed.result.text,
            tools=executed.tools,
            reasoning=executed.reasoning,
        )
        await bind_turn_writes(
            self.maker, owner_ctx, session_id=session_id, run_id=run_id, call_ids=call_ids
        )
        if executed.context_window and executed.context_used:
            with contextlib.suppress(Exception):
                await self.sessions.record_context(
                    owner_ctx,
                    session_id,
                    executed.context_used,
                    executed.context_window,
                    slots=executed.context_slots,
                )


def note_converse_handler(
    maker: async_sessionmaker[AsyncSession],
    router: LlmRouter,
    *,
    pipeline: AnalysisPipeline | None = None,
) -> Callable[[dict[str, Any]], Awaitable[object]]:
    """The registered `note_converse` handler, wired for the worker.

    The registry is built PER NOTE and holds six tools: the two graph writes bound to
    this note, `ask_owner`, the two entity reads inherited unchanged, and the clock. W4
    takes tools OFF that list per note, and the two subtractions are independent: FOUR of
    the six on a note the deterministic EMR importer owns, where neither graph write is
    bound at all (D9, `note_owned_by_emr` below); FIVE on a note whose body the owner did
    not write, where `ask_owner` is left unbound (D10); and THREE — the two entity reads
    and the clock — on a note that is both. Not the chat registry — not even a filtered
    view of it. Two reasons, and the second is the one that makes it structural rather
    than tidy:

    - a graph-write handler is bound to ONE note (its id, domain, chunks and handle
      table live in the writer), so there is no chat-session copy of it to filter down
      to. `readtools.build_registry` drops both sidecars outright for that reason;
    - it is assembled from an explicit list of NAMES rather than from `load_registry`'s
      directory scan, so "this persona reaches nothing else" is a property of what was
      BUILT, not of one `frozenset` field — and D16's allowlist, a second lock over the
      same six, still says which of them it may call. A tool reaches this persona only
      by being named in BOTH places, and the whole chat tool set (with its blobs,
      search and vision clients) still never enters the worker.

    `ask_owner` is the one of the six that is ALSO on the chat registry: the unattended
    first pass runs here, in the worker, but the owner's REPLY into the same thread
    arrives as an ordinary /chat turn (D8) and the agent may still be unable to proceed
    after it. It is not note-bound the way the graph writes are — it finds its
    conversation through `ToolContext.agent_session_id` — so one handler serves both.

    `pipeline` is the shared `AnalysisPipeline` (the worker's, with its embedder and
    settings store); one is built here when a caller has none, which is the harness case
    — resolution then runs without embedding layer 2, exactly as the write path does
    on a box with no embed client."""
    analyzer = pipeline if pipeline is not None else AnalysisPipeline(maker, router)
    entities = SqlAnalysisRepo(maker)
    tools_dir = Path(readtools.__file__).parent / "tools"
    # find_entity / read_entity / current_time, INHERITED UNCHANGED (TOOL_SURFACE): the
    # agent has to be able to see what the graph already says about a name before it
    # asserts against it, and to resolve "this morning" without guessing. They read
    # under the turn's narrowed `(note_domain, 'general')` scope — which is only
    # reachable at all because `note_ingest` now reads the knowledge base.
    inherited: dict[str, Any] = {
        **build_entity_handlers(entities),
        **build_clock_handlers(),
    }
    inherited = {k: v for k, v in inherited.items() if k in NOTE_READ_TOOLS}
    ask_owner = build_ask_owner_handlers(maker)

    def executor_for_note(note: NoteInfo, read_scopes: Sequence[str]) -> NoteTurnTools:
        writer = NoteGraphWriter(
            maker,
            analyzer,
            target=NoteTarget(
                note_id=uuid.UUID(note.id),
                domain=note.domain,
                captured_at=note.created_at,
                tz_offset_minutes=note.tz_offset_minutes,
                # Read from the note row: an
                # `owner_correction` note's attested facts force-supersede + pin
                # (`NoteTarget.is_correction`). This is the same value `is_third_party`
                # below already reads, so the conversation now branches on provenance in
                # two directions off one field — narrower for a stranger, authoritative
                # for the owner's own correction.
                provenance=note.provenance,
            ),
            # The WRITE session is the owner at FULL scope:
            # entity resolution layer 1 carries no domain predicate (narrowing mints
            # duplicates) and a floored fact write would be refused by RLS outright
            # (plan constraint 2). `read_scopes` is passed separately so the writer
            # withholds a cross-domain entity's NAME from the result text.
            write_ctx=SessionContext(principal_id="worker", principal_kind="owner"),
            read_scopes=read_scopes,
        )
        # W4's enforcement, both halves, and the reason it is HERE rather than in the
        # allowlist alone (constraint 9 / TOOL_SURFACE R2): a name with no handler behind
        # it cannot dispatch however the profile is resolved, so each narrowing gets a
        # second lock that fails independently of the first.
        #
        # D10: on a note the owner did not write, `ask_owner` is not BOUND — its sidecar
        # is never loaded, the model is never offered the verb, and there is no handler
        # for a later allowlist edit to make callable.
        # D9: an EMR note's facts are the importer's, so this registry binds no
        # graph-write handler for one. The narrowed profile says the same (the runner
        # applies `narrow_for_emr` before the turn).
        #
        # The two conditions are independent, so a note that is both keeps only the two
        # entity reads and the clock — matching the intersected allowlist exactly.
        toolset = NoteToolset(
            writer=writer,
            inherited=inherited if is_third_party(note.provenance) else inherited | ask_owner,
            writes_graph=not note_owned_by_emr(note),
        )
        return NoteTurnTools(
            executor=LoopTurnExecutor(
                router,
                note_registry(tools_dir, toolset.handlers()),
                slot_role=SlotRole.WORKSHOP,
            ),
            # The settle reads this pass's closing reading off it once the turn ends.
            writer=writer,
        )

    runner = NoteConverseRunner(
        maker,
        notes=SqlNotesRepo(maker),
        sessions=AgentSessionRepo(maker),
        runlog=AgentRunLog(maker),
        transcript=AgentTranscript(maker),
        # Never used once `executor_for_note` is set, which the line below always does.
        # An EMPTY registry keeps the fallback inert rather than accidentally permissive:
        # a fallback holding the tools would be a second, unbound path to them.
        executor=LoopTurnExecutor(router, ToolRegistry(()), slot_role=SlotRole.WORKSHOP),
        owner_principal_id=lambda: _owner_principal_id(maker),
        executor_for_note=executor_for_note,
        # The SAME pipeline the write tools commit through, so the end-of-pass settle
        # projects with the worker's embedder and settings store rather than a second,
        # thinner one.
        pipeline=analyzer,
    )
    return runner.note_converse
