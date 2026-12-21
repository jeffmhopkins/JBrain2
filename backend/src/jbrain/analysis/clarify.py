"""The owner answers, and the answer becomes part of the note.

W3/T2b of docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md — the second half of `ask_owner`.
W2 shipped the storage (`app.note_clarifications`, `SqlNotesRepo.append_clarification`)
with no caller, and the plan says in so many words that W3's ask is that caller. This is
where the caller lives, because D6's block is deliberately NOT a tool
(`TOOL_SURFACE.md`, "Verbs deliberately NOT tools": *the D6 clarification block (engine,
on every owner turn)*) — a model that had to remember to file the owner's answer would
sometimes not, and the answer would exist only as chat.

The chain, end to end:

1. the owner replies in the thread (an ordinary /chat turn — D8: the reply IS the on-reply
   turn, and the persona's reply-time tool set is a sibling's concern, not this module's);
2. `record_owner_reply` pairs that turn's answers — the structured ones the question
   block sent, and the free text — with the questions the ledger says the thread is
   waiting on, and appends each pair as a timestamped clarification block;
3. `append_clarifications` enqueues `ingest_note` INSIDE its own transaction, ONCE for
   the whole reply, so the note is re-chunked and re-embedded with the blocks in it (D7)
   and the graph re-derives from notes alone — a fact drawn from the answer has a real
   chunk of a real note to cite;
4. the conversation returns to `running`, the turn proceeds, and anything the owner left
   open is handed to the agent as a sentence (`owner_reply_notice`).

It also holds the note conversation's TOOL-CALL LEDGER — the fold, the recorder, and the
bind — because both turn paths need them and only one of the two can afford to import
`analysis/converse.py`. See the block comment above `SELF_RECORDED_TOOLS`.

Two things worth stating because they are not obvious:

**Why the state moves BEFORE the append.** They are separate transactions (the repo owns
the append's), so one of the two can land alone. Moving the state first means the failure
mode is a lost BLOCK: the note does not gain the owner's answer. That used to be called
recoverable "because the answer is still in the thread" — and R1c is what stopped it
being true, because an answers-only send carries the owner's words as `answers`, which is
turn-local. So the loss is made good deliberately rather than assumed away:
`api/agent.py` renders those answers into the turn's own text before it is persisted or
sent to the model (§3b I7 — the prose is the RENDERING of the turn, not its payload), and
`owner_reply_notice` tells the agent in words that the owner DID answer and that the
answers did not reach the note. The other order's failure mode is a `waiting_on_owner`
thread whose question was already answered and appended: the owner answers again, and the
note gains the same answer TWICE, as source text, in a corpus with no per-block eraser in
the PWA. Duplicated source text is the one of the two that cannot be undone from the
owner's side.

What neither order survives is the PROCESS dying between the two transactions — an
Ops → Update quiesce is a `stop -t 30`, so it is reachable. The claim has committed, the
append has not, and the thread sits `running` with no block, no re-ingest and no notice
until `reclaim_stale` flips it to `failed` a `STALE_CONVERSATION` later, at which point
the question leaves the inbox and the owner's answer is gone. Unchanged by R1c and not
made worse by it (the window is the same two transactions it always was), but it is the
one hole in this paragraph's reasoning and it is a crash, not an exception — no `except`
here can close it. Closing it means the claim and the append sharing a transaction, which
means the repo giving up owning the append's, and that is a bigger change than this wave.

0204's unprompted ADDITION takes the thread by the other door (`reopen`, from `settled`)
and so inherits this same window, with one consequence of its own: the note's thread
reads *analysing* in the PWA for the whole `STALE_CONVERSATION` before the reclaim, where
before it simply stayed settled and lost his words. Only on a process death — an ordinary
exception in the append returns an `OwnerReply` with `claimed` set, and `/chat` runs
`close_owner_reply` on it, which settles the thread on the way out. Named here rather than
engineered around because the ordering is forced: the hold has to commit BEFORE the append
enqueues the re-reading, or the re-reading is exactly what it was added to stand off.

**Why only text the OWNER TYPED may become a block.** Not every `/chat` turn carries owner
prose. `ChatRequest.proposal_outcome` and `.deferred_outcome` mark a turn whose `message` the
SERVER wrote — an enact summary ("Enacted 1 of 1 — 1 approved…"), a finished off-turn
analysis — framed as a DATA report rather than as something Jeff said, which is why
`_record_transcript` already declines to record one as a user turn. Filing one here would be
strictly worse than a cosmetic slip: it pairs machine text with the agent's open question,
appends the pair to the owner's own note as source text, re-ingests it so it becomes chunks,
embeddings and citable facts, and consumes the question (the `running` latch below) so the
owner's REAL answer can never be paired with it. That is the wrong-sentence-in-the-corpus
failure this module exists to prevent, so `owner_authored=False` returns before anything
moves: the thread stays `waiting_on_owner` and the question stays open, which is the truth.

**A note that moved under the thread.** `note_conversations.note_body_sha` is the sha of
the body the pass read, shipped in W2 with no reader — this is the reader. Compared here
against the note's composed text as it stands, it answers one question the reply path
genuinely has to ask: has anything OTHER than this conversation changed the note since it
was read? On a match, the answer is appended and the sha is re-stamped, because the thread
has seen every character of the new composed text (the question was asked in it and the
answer typed into it), so the field keeps meaning what it says. On a mismatch the block is
still appended — the owner answered the question that was asked, and that is true whatever
else happened to the note — but the stale sha is left standing, so the field goes on
saying "this thread has not read the note as it now stands", which is the only statement
that is true.
"""

from __future__ import annotations

import contextlib
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.agents import AgentProfile, narrow_for_emr
from jbrain.agent.asktools import ASK_OWNER_TOOL, open_questions
from jbrain.analysis.settle_owner import CONVERSATION
from jbrain.db.session import SessionContext, scoped_session
from jbrain.ingest.emr.ownership import emr_owned
from jbrain.models.agent import AgentTurn
from jbrain.models.note_conversation import (
    MAX_ARG_CHARS,
    SETTLED,
    AskedQuestion,
    NoteConversationRepo,
    note_body_sha,
    questions_from_args,
    state_for_stop,
)
from jbrain.notes.service import NotesRepo

if TYPE_CHECKING:  # `analysis/pipeline.py` drags the LLM stack; only the TYPE is needed
    from jbrain.analysis.pipeline import AnalysisPipeline

log = structlog.get_logger()

# How many structured answers one reply may carry. Capped the way `attachment_ids` is —
# an over-cap list is truncated, never 422'd — and sized above the ask's own `maxItems`
# so a legitimate send of every answer can never be the thing that gets clipped.
MAX_ANSWERS = 10


NOTE_CONVERSE_AGENT = "note_ingest"
"""The persona whose sessions are note conversations. Spelled here rather than imported
from `analysis/converse.py`, which drags the whole turn runner (and through it the LLM
stack) into the API process for the sake of one string."""


def capped_answers(answers: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """The structured half of one reply, capped and cleaned — and flattened to ONE LINE.

    Named rather than inlined so the cap is a thing a test can exercise: a truncation
    that only Pydantic's acceptance is pinned against is a truncation nothing pins.

    **The flattening is what makes the `Q:`/`A:` boundary a property of the code** (R3f's
    second review, finding 4). `AnswerIn.answer` is an unconstrained `str`, and both the
    note's clarification block (`notes.compose.clarification_block`) and the reply turn's
    own text render it as `A: {answer}` — so an answer carrying `\n\nQ: …\nA: …` forges a
    second pair inside the persisted text, one nobody asked and nobody answered. That was
    inert only because the PWA's inputs cannot produce a newline, which is a property of
    ONE CLIENT and the exact argument the review rejected a wave ago: `/chat` is an
    ordinary authenticated endpoint and the next client is a script. `_one_line` collapses
    the question for the same reason; this is the other half of that pair."""
    return [(i.strip(), " ".join(a.split())) for i, a in answers[:MAX_ANSWERS] if a.strip()]


def answers_over_cap(answers: Sequence[tuple[str, str]]) -> list[str]:
    """What `capped_answers` CUT — the owner's words that never reach `_pair` at all.

    R3's third review, finding 4. The cut happens before the pairing, so a truncated
    answer can never appear in `_pair`'s `dropped` however carefully that function
    accounts for itself — and `owner_words_reached_note` reads `dropped` to decide
    whether the turn keeps a fact verb. Unreachable TODAY, because `ask_owner.tool` caps
    `questions` at 5 and `MAX_ANSWERS` is 10, but that is an arithmetic coincidence
    between two constants in two modules, not a guard: either moving closes the gap
    silently. So the cut is reported rather than argued away."""
    return [" ".join(a.split()) for _, a in answers[MAX_ANSWERS:] if a.strip()]


# --- the tool-call ledger, shared by BOTH turn paths -------------------------
#
# It lives HERE, beside `close_owner_reply`, and not in `analysis/converse.py`, for the
# same reason `NOTE_CONVERSE_AGENT` is spelled above: `api/agent.py` is the reply turn's
# seam and importing the worker's turn runner into the API process to reach a fold and
# two inserts is not a trade worth making. `converse.py` imports these instead.
#
# Why the recorder sits at the TURN seam on both paths rather than inside the shared tool
# dispatch — the direction W2 left open, and the one W4c did not take. The dispatch serves
# every agent and knows nothing of note conversations, so recording there means threading
# a note-conversation hook through every tool that could ever run in one. Recording at the
# turn seam instead keeps the two paths SYMMETRIC: the same `ledger_rows` fold, the same
# `record_tool_call` loop, the same bind-by-run-id, on the unattended pass and the owner's
# reply alike — rather than making the reply turn stricter than the pass it continues. The
# non-atomicity that buys (rows can land with no turn to bind to, or a write can land with
# no row) is not a new failure mode: `converse._record` already reasons about exactly that
# reachable partial, and both paths answer it the same way — a ledger that did not land
# means the conversation does not reach `settled`, so constraint 6's sweep never reads a
# half-written ledger.

SELF_RECORDED_TOOLS = frozenset({ASK_OWNER_TOOL})
"""Tools that write their OWN ledger row, inside the transaction that carries the change
the row records. `ask_owner` is the first: its question has to be durable at ask time,
because the owner can reply before the turn's post-hoc recorder ever runs, and the reply
path reads that row to know what it is answering."""


@dataclass(frozen=True)
class LedgerRow:
    """One tool call as the ledger records it — what the call CLAIMED, in call order."""

    name: str
    args: dict[str, Any]
    ok: bool
    detail: str
    entity_ids: tuple[str, ...]
    domains: tuple[str, ...]
    # The fact rows the call WROTE (empty for every read tool, and for a write that
    # landed nothing). The settle TAIL's projection set is the union of these; the
    # sweep's `touched` is NOT (R3) — it comes off the pass's closing reading, because
    # what a producer wrote never licenses a release of what it no longer says.
    fact_ids: tuple[str, ...] = ()


def ledger_rows(tool_steps: Sequence[Mapping[str, Any]]) -> list[LedgerRow]:
    """Fold a turn's `TranscriptAccumulator.tool_steps()` into ledger rows.

    Pure, and separately tested against a REAL accumulator fed a real tool event stream.

    `entity_ids`/`domains` come from the step's resolved-entity chips
    (`ToolOutcome.entities`) and `fact_ids` from its WRITE chips (`ToolOutput.facts` /
    `contracts.FactWriteRef`) — both reported by the write path itself, never inferred
    from what the model ASKED for: `resolve_entity`/`close_reading` surface the rows they
    actually wrote, and a call that wrote nothing surfaces nothing. What reads it back is
    the settle's TAIL — what this conversation touched is what wants reprojecting — and
    NOT the sweep: `touched` is the closing reading's own fact ids (R3,
    `settle_conversation`), because a record of writes cannot say what the note stopped
    saying.

    A write's domain is unioned from both chips — a fact's domain is the floored and
    ratcheted one the write path chose, which can be strictly above its entity's.

    `detail` is capped for the same reason `args` is — a hostile body can drive a large
    tool summary onto a disk the owner cannot reclaim from a terminal (CLAUDE.md #10)."""
    rows: list[LedgerRow] = []
    for step in tool_steps:
        if step.get("name") in SELF_RECORDED_TOOLS:
            # Already on the ledger, written by the handler inside the transaction that
            # made the change it records (`agent/asktools.py`). Recording it again here
            # would give one ask two rows, and the reply path reads the NEWEST `ask_owner`
            # to build the clarification block — a duplicate is not just noise, it is a
            # second row that could outlive a rollback of the first. This skip is what
            # keeps a REPLY turn that ends in another question to one row as well: that
            # turn's `ask_owner` self-recorded on its way through, and then arrives here
            # again on `acc.tool_steps()`.
            continue
        entities = [e for e in step.get("entities", []) if isinstance(e, Mapping)]
        facts = [f for f in step.get("facts", []) if isinstance(f, Mapping)]
        ids = tuple(str(e["entity_id"]) for e in entities if e.get("entity_id"))
        fact_ids = tuple(str(f["fact_id"]) for f in facts if f.get("fact_id"))
        domains = tuple(
            sorted(
                {str(e["domain"]) for e in entities if e.get("domain")}
                | {str(f["domain"]) for f in facts if f.get("domain")}
            )
        )
        rows.append(
            LedgerRow(
                name=str(step.get("name", "")),
                args=dict(step.get("args") or {}),
                # `tool_steps()` settles an interrupted step to ok=False itself; the
                # `is True` keeps a malformed step out of the truthy `writes()` union.
                ok=step.get("ok") is True,
                detail=str(step.get("summary") or "")[:MAX_ARG_CHARS],
                entity_ids=ids,
                fact_ids=fact_ids,
                domains=domains,
            )
        )
    return rows


async def record_turn_writes(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    session_id: str,
    tool_steps: Sequence[Mapping[str, Any]],
) -> list[uuid.UUID]:
    """Record one turn's calls on the ledger, UNBOUND, and return their ids for
    `bind_turn_writes`.

    Unbound because the assistant turn may not exist yet: the unattended pass records
    before it writes the exchange, so a call is on the ledger as it happened rather than
    only if the turn that made it survived to be persisted. The reply path could bind in
    one step, but does not — sharing this seam is what keeps the ledger's shape identical
    on both paths, which is the property `NoteConversationRepo.writes()` unions over.

    Raises. Both callers decide what a failure means for their own state, and both answer
    it the same way: the conversation must not reach `settled` on a ledger that did not
    land."""
    rows = ledger_rows(tool_steps)
    if not rows:
        return []
    repo = NoteConversationRepo()
    call_ids: list[uuid.UUID] = []
    async with scoped_session(maker, ctx) as s:
        for row in rows:
            call = await repo.record_tool_call(
                s,
                session_id,
                name=row.name,
                args=row.args,
                ok=row.ok,
                detail=row.detail,
                entity_ids=row.entity_ids,
                fact_ids=row.fact_ids,
                domains=row.domains,
            )
            call_ids.append(call.id)
    return call_ids


async def bind_turn_writes(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    session_id: str,
    run_id: str,
    call_ids: Sequence[uuid.UUID],
) -> bool:
    """Bind the calls `record_turn_writes` just wrote to THIS run's assistant turn.

    Identified by an exact predicate, never by "the newest assistant row in the session"
    and never by "whatever is unbound". `record_exchange` stamps `run_id` on both rows it
    writes and a run writes one assistant turn, so `(session, run, assistant)` names
    exactly the exchange these calls belong to. A note session holds more than one
    exchange the moment the owner replies, and under that every ordering heuristic is a
    guess about which exchange a tool call came from — the D3 chip would render one
    turn's writes under another's answer. `scalar_one_or_none` says so out loud: two
    assistant turns for one run would be a fault in the transcript writer, and raising
    beats binding the ledger to a coin flip.

    Returns whether the binding landed. `False` — no assistant turn for this run — is a
    real outcome on both paths, because both persist the transcript best-effort: the rows
    stay on the ledger with a NULL `turn_id`, which costs the D3 chip its grouping and
    costs `writes()` nothing, since the sweep unions over the SESSION."""
    if not call_ids:
        return True
    async with scoped_session(maker, ctx) as s:
        turn_id = (
            await s.execute(
                select(AgentTurn.id).where(
                    AgentTurn.session_id == uuid.UUID(session_id),
                    AgentTurn.run_id == uuid.UUID(run_id),
                    AgentTurn.role == "assistant",
                )
            )
        ).scalar_one_or_none()
        if turn_id is None:
            return False
        await NoteConversationRepo().bind_turn(s, session_id, str(turn_id), call_ids=call_ids)
    return True


async def record_reply_writes(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    session_id: str,
    agent: str,
    run_id: str,
    tool_steps: Sequence[Mapping[str, Any]],
) -> bool:
    """Put the OWNER REPLY turn's tool calls on the ledger, the way the unattended pass
    puts its own there. Returns whether the ledger is complete for this turn.

    This is what makes `ConversationWrites.facts` a whole-CONVERSATION union rather than a
    whole-PASS one. The reply turn is an ordinary `/chat` turn, so before this existed a
    `resolve_entity` / `assert_fact` / `correct_fact` the owner's own answer prompted
    reached the graph and the D3 chip and never reached the ledger — and constraint 6's
    sweep retracts every unpinned fact of the note that is NOT in `touched`, so wiring it
    over that ledger would have retracted exactly those writes.

    Must run BEFORE `close_owner_reply`: the sweep fires on the state that call sets, so
    the ledger has to be complete before the state flips.

    Never raises — the owner's turn already happened, its writes already committed in
    their own transactions, and 500ing the response would neither un-write them nor
    recover the row. The FALSE return is what the cost of that suppression is paid with:
    an unrecorded write is a fact the sweep would retract, so a caller that cannot record
    must not let the conversation claim `settled` (see the call site in `api/agent.py`,
    which degrades the close to `record_failed` — the same `stop_reason` the unattended
    pass lands on when its own recorder fails)."""
    if agent != NOTE_CONVERSE_AGENT:
        return True
    try:
        call_ids = await record_turn_writes(
            maker, ctx, session_id=session_id, tool_steps=tool_steps
        )
    except Exception as exc:  # noqa: BLE001 — the owner's turn stands; the state degrades
        log.warning("note_reply.ledger_failed", session_id=session_id, error=repr(exc))
        return False
    if not call_ids:
        return True
    # The BIND is not part of that verdict: the rows are already on the ledger, so
    # `writes()` is complete whether or not they carry a `turn_id`. An unbound row costs
    # the D3 chip its grouping, and nothing costs the sweep a fact.
    bound = False
    with contextlib.suppress(Exception):
        bound = await bind_turn_writes(
            maker, ctx, session_id=session_id, run_id=run_id, call_ids=call_ids
        )
    log.info("note_reply.ledger_recorded", session_id=session_id, calls=len(call_ids), bound=bound)
    return True


@dataclass(frozen=True)
class OwnerReply:
    """What the reply path did with one owner message."""

    answered: list[tuple[str, str]]
    """The (question, answer) pairs this message PAIRED, in the order they were asked —
    `clarified` says whether they landed. Empty when the thread was waiting and nothing
    could be paired: a ledger with no recorded ask, or a reply whose every structured
    answer named a question that is not open."""

    unanswered: list[str]
    """The questions of the open set this message left open (O11 (ii)). They are not
    durable state anywhere: this list IS their survival, handed to the agent on its reply
    turn as a sentence, and the agent re-raises what it is still stuck on."""

    clarified: bool
    """Whether this turn's words actually landed on the note as blocks — answers, the
    owner's own unprompted ADDITIONS (0203), or both. False means the note is unchanged
    and no re-ingest was queued — and R1c is why that needs a consumer: on an answers-only
    send the owner's words are `ChatRequest.answers`, which is turn-local, so the block was
    their only durable home. `owner_reply_notice` reads this field and tells the agent
    plainly that Jeff DID answer and that his answers did not reach the note;
    `owner_turn_text` puts the words themselves on the turn."""

    note_moved: bool
    """Whether the note had changed under the conversation since it was read."""

    claimed: bool
    """Whether THIS turn took the thread LIVE, and so owes it a close.

    Two transitions now set it, and the field means the thing they have in common rather
    than either one: `waiting_on_owner -> running`, which also consumes the open question
    set, and `settled -> running`, which consumes nothing. The second was added because an
    unprompted addition enqueues the note's re-reading, and the worker would start it
    while this turn was still streaming — both then landing in one thread by completion
    time, which is how a re-read came to sit ABOVE the reply that caused it on the owner's
    screen. Holding the thread makes the live slot mean what it says.

    Required rather than derived from "an `OwnerReply` exists": a reply whose every answer
    was dropped, or one that lost the claim race, returns an `OwnerReply` and took
    nothing. `close_owner_reply` ends only the thread its own turn took — read the
    `reopened` argument there for what closing somebody else's `running` pass costs, which
    is a live pass declared settled and swept against an empty ledger."""

    dropped: list[str] = field(default_factory=list)
    """The owner's words on this turn that reached NO note.

    THREE ways it fills, and none is an error path: a structured answer naming a question
    the open set does not carry (a reopened thread replaying a stale block, `_pair`'s
    first rule); the earlier answer of a REPEATED question id, which last-writer-wins
    overwrites (`_pair`'s third bullet); and an answer past `MAX_ANSWERS`, cut by
    `answers_over_cap` before `_pair` ever sees the list. The append paths add a fourth on
    failure: a pairing that succeeded onto a note that would not take it.

    ⟲ **There used to be a fourth, and it was the commonest: free text beside ANY
    structured answer** — §3b I7's one send carries the tapped answers AND whatever is in
    the box, and `_pair` would not pair prose with a question the owner was not answering
    with it. That prose is now an `addition` block (O16, decided option 1), so the words
    land instead of being reported lost. What still fills this list is an ANSWER that
    could not be placed, which no block shape can hold: an answer to a question nobody
    can name is not an addition, it is an answer to nothing.

    It is the half of "did the owner's words become note text" that `clarified` cannot
    see: `clarified` says SOMETHING landed, this says something did not, and
    `owner_words_reached_note` is the conjunction. A write verb bound on a turn with a
    non-empty `dropped` would let the agent record what only the transcript holds."""

    additions: list[str] = field(default_factory=list)
    """The owner's unprompted words that became `addition` blocks on the note this turn
    (0203). `clarified` says whether the append landed, exactly as it does for `answered`.

    Carried separately from `answered` because the agent is told a different thing about
    each: an answer closes a question it asked, an addition is Jeff coming back to the
    note with something no question was open for — which is what `owner_reply_notice`
    has to say, and what makes the write verbs on this turn legitimate."""


async def reply_profile_for_session(
    maker: async_sessionmaker[AsyncSession],
    notes: NotesRepo,
    ctx: SessionContext,
    *,
    session_id: str,
    agent: str,
    profile: AgentProfile,
) -> AgentProfile:
    """Narrow a note conversation's ON-REPLY profile for the note ROW: the EMR
    subtraction (W4/D9, `ingest/emr/ownership.py`).

    `/chat` resolves the wide on-reply set through `agent_for_owner_reply`; this is the
    subtraction from it that needs the conversation row and the note behind it. It lives
    here rather than in the route because it needs those, which this module already
    reads — and because the route must be able to call it unconditionally: a non-note
    persona, an unknown session, or a note the importer does not own all return the
    profile unchanged.

    ⟲ **The unprompted-reply narrowing used to be here too, keyed on the thread's STATE,
    and it has moved to the route** (R3's second review, finding 2). It was applied here
    because this is the last moment `waiting_on_owner` is still legible — `claim_waiting`
    flips it to `running` — but the state is a PROXY, and a wrong one: the invariant the
    narrowing defends is "the owner's words became note text", and a waiting thread can
    fail it three ways (the designed send's dropped prose, a failed append, an
    `owner_authored=False` turn). It is now keyed on `record_owner_reply`'s own outcome,
    which is the invariant itself — see `owner_words_reached_note`. This half stays where
    it is because it depends on the note row and on nothing the reply does.

    FAILS CLOSED, at every step: no conversation row, no note, a soft-deleted note, or a
    raised exception all narrow. This half shipped failing OPEN, on the reading that the
    narrowing is a correctness guard rather than a firewall; W4's merge flipped it, and
    the reason is the OTHER predicate. `thirdparty.conversation_is_third_party` asks the
    SAME two questions of the SAME two rows on this same turn and fails closed, so a note
    read that blips already narrows the turn — to the third-party set, which still holds
    `resolve_entity` and (since R3 took `assert_fact` off the unattended set this one is
    derived from) `close_reading`, the verb that WRITES the graph and licenses a
    retraction. Failing open here meant a blip left the graph
    writes bound on precisely the notes where a write is unsupersedable: `correct_fact`
    at an empty address commits active + PINNED, and a pinned lab head makes every later
    import of that reading `held`. The cost of the closed direction is that one reply
    turn on an EMR note loses verbs it would not have been allowed to use anyway — the
    unattended pass narrowed on the same predicate, and the worker's per-note registry
    binds no write handler for such a note either way.
    """
    if agent != NOTE_CONVERSE_AGENT or profile.tools is None:
        return profile
    try:
        async with scoped_session(maker, ctx) as s:
            conversation = await NoteConversationRepo().get(s, session_id)
        if conversation is None:
            log.warning("note_reply.no_conversation_row_for_emr", session_id=session_id)
            return narrow_for_emr(profile)
        note = await notes.get_note(ctx, str(conversation.note_id))
    except Exception as exc:  # noqa: BLE001 — an unreadable note is a note we narrow for
        log.warning("note_reply.emr_check_failed", session_id=session_id, error=repr(exc))
        return narrow_for_emr(profile)
    if note is None:
        log.warning("note_reply.note_gone_for_emr", session_id=session_id)
        return narrow_for_emr(profile)
    if not emr_owned(note.domain, note.destination, [a.media_type for a in note.attachments]):
        return profile
    return narrow_for_emr(profile)


async def record_owner_reply(
    maker: async_sessionmaker[AsyncSession],
    notes: NotesRepo,
    ctx: SessionContext,
    *,
    session_id: str,
    agent: str,
    message: str,
    answers: Sequence[tuple[str, str]] = (),
    owner_authored: bool = True,
) -> OwnerReply | None:
    """Turn the owner's reply into clarification blocks on the note — the answers it
    pairs with open questions, and the words it carries that answer nothing. `None` when
    the turn puts no text on the note at all: not a note conversation, no conversation
    row, not written by the owner, empty, or a reply that lost the race for a question set
    another reply had already claimed.

    ⟲ **"Not waiting" used to be in that list, and removing it is O16 decided (option
    1).** A thread that is not waiting was the whole of the gap: the owner opening a note
    he saved yesterday and typing "actually the dentist is Dr. Ashcote" reached no note
    anywhere, because D6 pairs a QUESTION with an ANSWER and there was no shape for a
    sentence nobody asked for. Migration 0203 is that shape — an `addition` block, the
    owner's words with no question — so an unprompted reply now files one, the note is
    re-ingested like any other text change, and the turn's write verbs are legitimate
    because what he said IS on the note. The same shape catches the prose beside a tap,
    which the designed send produces on a thread that IS waiting.

    What did NOT change with it: the question set is still consumed by a claim
    (`claim_waiting`) and only a WAITING thread has one, so an unprompted addition claims
    nothing, reopens nothing, and ends nothing — `claimed` on the result is what says so.

    `answers` is the structured half of the send: `(question_id, answer)` pairs the PWA's
    question block produced, each id one the open set carries (§3b I7 — a joined prose
    string gives this function no way to say WHICH answer answers which question, and a
    mispaired block is a wrong sentence in the owner's own note). The free text in
    `message` is the other half, and the two are paired by the rules below.

    `owner_authored=False` for a turn whose `message` the SERVER composed (a proposal
    enact outcome, a deferred-tool result): it is a DATA report on the channel, not
    Jeff's answer, and the docstring above says why filing one is the worst thing this
    module could do. The structured `answers` are dropped with it, for exactly the same
    reason — that turn's payload is the server's, not Jeff's. Defaulted True so a caller
    must say so deliberately, and checked here rather than only at the call site so the
    rule is the function's, not the caller's.

    Never raises: a reply that cannot be filed must still be a reply the agent can read,
    so every failure here degrades to "the block did not land" and the turn goes on.
    """
    if agent != NOTE_CONVERSE_AGENT:
        return None
    if not owner_authored:
        return None
    # Sanitized HERE and not only on the turn text, and that is R3f's third review,
    # finding 3a. `prose` is what `_pair` files into `answered`, which `compose
    # .clarification_block` renders verbatim as the durable `A:` of a block on the note —
    # so a reply the turn showed sanitized was written to the NOTE raw, and the two
    # disagreed on every prose-only reply. The note is the sole source of truth (D6): a
    # `Q:`/`A:` pair the owner typed becomes note text that the next reading takes as the
    # channel's own labeling of someone else's words. One call closes both.
    # `_pair_trim` rather than `.strip()`, so "the owner said nothing" is the same
    # judgment on both sides of the wire (the PWA gates its send on `String.trim()`).
    prose = _pair_trim(_strip_pair_labels(message))
    structured = capped_answers(answers)
    # What the cap CUT rides along to every `OwnerReply` below: those answers reach no
    # note, and `owner_words_reached_note` is the reader that has to know (finding 4).
    # The `None` returns below carry it nowhere and need not — each is "this message
    # answered nothing at all" (the thread is not waiting, the claim was lost, the row
    # would not read), and `owner_words_reached_note(None)` is False, so such a turn
    # holds no write verb either way.
    over_cap = answers_over_cap(answers)
    # ⟲ **`over_cap` is in this condition, and that is R3's fourth review, finding 4.**
    # The condition used to read `not prose and not structured`, and this is the one
    # return the cut did not ride — it returns `None` while the owner HAS answered. A
    # send whose every in-cap answer is blank leaves `structured` empty, so a real answer
    # sitting past `MAX_ANSWERS` fell out here as "the owner said nothing": his answer
    # discarded, the thread still `waiting_on_owner`, and the agent told NOTHING — the
    # exact silence `dropped` exists to end. The write side was already safe
    # (`owner_words_reached_note(None)` is False), so what it cost was the NOTICE, which
    # is the whole deliverable of a turn that lost the owner's words.
    #
    # A turn carrying a cut answer is a REPLY, so it takes the ordinary reply path: the
    # claim, a pairing that places nothing, and an `OwnerReply` whose `dropped` says his
    # words reached no note. It must NOT short-circuit to an `OwnerReply` from here
    # instead — that object is what tells the caller a block landed and what the turn may
    # write off the back of it, and one minted before the append would claim a landing
    # that never happened. (⟲ It used to say `close_owner_reply`'s `reopened` is "this
    # call returned one". It is not, since 0203: a reply that claimed nothing returns an
    # `OwnerReply` too, and `claimed` is the field that answers that question now.)
    if not prose and not structured and not over_cap:
        # An attachment-only turn, say. Nothing to record as an answer, and the thread
        # stays `waiting_on_owner` — the questions are still open, which is the truth.
        return None

    repo = NoteConversationRepo()
    claimed = False
    try:
        async with scoped_session(maker, ctx) as s:
            conversation = await repo.get(s, session_id)
            if conversation is None:
                # No note behind this session, so there is nothing to append to. Every
                # other thread state is now a home for the owner's words: a thread that
                # is not waiting has no open question, and what he typed into it is an
                # `addition` (O16 option 1) rather than the refusal it used to be.
                return None
            note_id = str(conversation.note_id)
            stored_sha = conversation.note_body_sha
            waiting = conversation.state == "waiting_on_owner"
            open_set = await open_questions(s, repo, session_id) if waiting else []
            # The question SET is consumed HERE, before the append: this transition is
            # what says "that set has been consumed", and it is the latch that stops a
            # second reply appending the same answers again.
            #
            # `claim_waiting`, not `set_state`, and the difference is the whole property.
            # The read above is unlocked and `/chat` takes no per-session lock, so two
            # overlapping replies both see `waiting_on_owner`; `set_state`'s UPDATE
            # filters on `_ALLOWED_SOURCES["running"]`, which contains `running`, so the
            # loser's UPDATE matches the winner's committed row and BOTH proceed. A
            # conditional UPDATE on `waiting_on_owner` is what actually serializes them —
            # exactly one claims, the loser returns None and files nothing at all, and two
            # replies can never answer the same question twice. (⟲ It used to say the
            # loser returns None "just as a non-waiting thread does". A non-waiting thread
            # no longer returns None — it files an `addition` — and the loser of a race
            # still must not, because its words are the same words the winner just filed.)
            #
            # What a PARTIAL send leaves behind still needs no claim of its own, and that
            # is O11 (ii) paying for itself: an unanswered question is not durable state,
            # it is a SENTENCE handed to the agent on its reply turn
            # (`owner_reply_notice`), and the agent re-raises it if it is still stuck.
            # Hence no per-question claim, no new table, no migration.
            #
            # Only a WAITING thread has a set to consume. An unprompted addition has no
            # set — it takes the thread by the other door (`reopen`, AFTER this block),
            # which is refused on `running`: that state is the worker's own live pass,
            # and not this turn's to take or to end.
            if waiting:
                if not await repo.claim_waiting(s, session_id):
                    return None
                claimed = True
    except Exception as exc:  # noqa: BLE001 — a reply the engine cannot file is still a reply
        log.warning("note_reply.claim_failed", session_id=session_id, error=repr(exc))
        return None

    if not waiting:
        # An unprompted addition into a SETTLED thread still has to HOLD it while its turn
        # runs. The append below enqueues the note's re-reading, and the worker will
        # happily start it while this turn is still streaming. Both then land in the same
        # thread by completion time, so the owner's screenshot showed a re-read ABOVE the
        # reply that caused it. Reopening makes the live slot mean what it says: the
        # re-reading's own `reopen` finds the thread live, skips, and the reconciler
        # re-drives it once this turn has closed and released it.
        #
        # `claimed` is what the winner of EITHER door sets, because it is one question —
        # "did this turn take the thread, and so owe it a close?" — and `close_owner_reply`
        # is the answer. It is NOT "a question set was consumed": nothing downstream asks
        # that, and giving the field that second meaning is how this turn came to hold a
        # thread it never released.
        #
        # ITS OWN SESSION, and the suppress OUTSIDE it — both load-bearing, and the second
        # is a review finding rather than style. This ran inside the read's transaction
        # with the suppress around the call alone, which does not do what it says: a
        # DBAPI-level failure in the UPDATE (the one-live `IntegrityError`, a statement
        # timeout, a deadlock) was swallowed here but left the transaction DEACTIVATED,
        # and `scoped_session`'s commit on exit then raised `PendingRollbackError` from
        # outside the suppress — into the `except` above, which returns None. No pairing,
        # no append, no re-ingest, no notice: the owner's typed words dropped by exactly
        # the state transition the comment promised would never cost them. Wrapping the
        # whole `async with` is what makes "falls through to the old behavior" true.
        with contextlib.suppress(Exception):
            async with scoped_session(maker, ctx) as s2:
                claimed = await repo.reopen(s2, session_id)

    if waiting and not open_set:
        # `ask_owner` writes the ledger row and the state in one transaction, and `_fit`
        # is what keeps that row readable however the model filled it, so this is
        # unreachable short of a hand-edited row. `open_questions` does NOT reach past an
        # empty newest ask to avoid landing here: the older set is one the owner already
        # answered, so pairing this reply against it would file his words under a closed
        # question — the same wrong sentence in his own note as a fabricated one, with a
        # real question on it.
        log.warning("note_reply.no_recorded_question", session_id=session_id, note_id=note_id)

    # With no open set, `_pair` places nothing and every rule below reads the same way it
    # does on a thread that has one: a structured answer names a question nobody can find,
    # so it is dropped; prose answers no question, so it becomes an `addition`. That is
    # why the anomaly above logs and falls through rather than returning — the owner's
    # typed words have a home now, and short-circuiting would be the old refusal wearing a
    # warning.
    answered, paired_out, addition = _pair(open_set, structured, prose, session_id=session_id)
    dropped = over_cap + paired_out
    pairs = [(q.question, answered[q.id]) for q in open_set if q.id in answered]
    unanswered = [q.question for q in open_set if q.id not in answered]
    additions = [addition] if addition else []

    moved = False
    try:
        current = await notes.get_note(ctx, note_id)
        moved = current is not None and note_body_sha(current.body) != stored_sha
        # ONE call for both halves of the send, which is what keeps one turn to one
        # re-ingest: `append_clarifications` flips `ingest_state` and enqueues
        # `ingest_note` once for everything it writes.
        clarified = await notes.append_clarifications(
            ctx, note_id, pairs=pairs, additions=additions, session_id=session_id
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("note_reply.append_failed", session_id=session_id, error=repr(exc))
        # The pairing succeeded and the APPEND did not, so nothing this turn placed
        # reached the note — the paired answers and the addition alike join whatever
        # `_pair` had already dropped.
        return OwnerReply(
            answered=pairs,
            unanswered=unanswered,
            clarified=False,
            note_moved=moved,
            claimed=claimed,
            dropped=[a for _, a in pairs] + additions + dropped,
        )
    if clarified is None:
        # The note is gone (soft-deleted). Nothing can be appended to it. ⟲ This used to
        # read "a turn that claimed the thread has already put it back in `running`, so
        # nothing holds the note's live slot", which is backwards — `running` IS the hold.
        # It holds, and `close_owner_reply` releases it on the way out of the turn, which
        # is the same release every other path gets. A soft-deleted note has no re-reading
        # to stand off anyway, so the hold costs nothing here either way.
        log.info("note_reply.note_gone", session_id=session_id, note_id=note_id)
        return OwnerReply(
            answered=pairs,
            unanswered=unanswered,
            clarified=False,
            note_moved=moved,
            claimed=claimed,
            dropped=[a for _, a in pairs] + additions + dropped,
        )

    if not moved and (pairs or additions):
        # An `addition` earns the re-stamp on the same grounds an answer does, and they
        # are the grounds rather than the thread's state: the words were typed INTO this
        # thread on this turn, so a conversation that had read the note as it stood has
        # read it as it now stands. The one case where that is thin is an addition onto a
        # thread the WORKER is mid-pass on — the row has the words and the live pass's
        # context does not — and it costs nothing today, because the only reader of this
        # field is the `moved` comparison four lines up. Anything that grows a second
        # reader (O4's parked-thread edit is the candidate) has to re-derive this.
        with contextlib.suppress(Exception):
            async with scoped_session(maker, ctx) as s:
                await repo.set_body_sha(s, session_id, note_body_sha(clarified.body))
    log.info(
        "note_reply.clarified",
        session_id=session_id,
        note_id=note_id,
        note_moved=moved,
        answered=len(pairs),
        unanswered=len(unanswered),
        dropped=len(dropped),
        additions=len(additions),
        claimed=claimed,
    )
    return OwnerReply(
        answered=pairs,
        unanswered=unanswered,
        clarified=bool(pairs or additions),
        note_moved=moved,
        claimed=claimed,
        dropped=dropped,
        additions=additions,
    )


def _pair(
    open_set: Sequence[AskedQuestion],
    structured: Sequence[tuple[str, str]],
    prose: str,
    *,
    session_id: str,
) -> tuple[dict[str, str], list[str], str]:
    """Where each part of one reply goes: which open question it answers (keyed by
    question id), what could NOT be placed, and what becomes an unprompted ADDITION to
    the note.

    The second element is the load-bearing addition of R3's second review (finding 2):
    a dropped sentence reaches no note, and the reply turn's `assert_fact` is bound on
    "his words became note text", so the function that decides which words did has to
    report which did not. Returning it beats re-deriving it at the call site, which
    would be the same rules written twice. It does NOT cover what never arrived here —
    the structured list is capped before this call, and `answers_over_cap` is that half.

    The THIRD element is O16 decided (option 1). Prose the rules below cannot pair used
    to be a loss to report; migration 0203 gives it a block of its own — the owner's
    words, no question — so it is now a place to put it. At most one per turn: one send
    carries one box of typed text.

    Four rules, and each is there because the alternative writes a sentence into the
    owner's own note that nobody said — or loses one without saying so:

    - **A structured answer naming an id the open set does not carry is DROPPED.** A
      reopened old thread replays its ask step's `args` straight out of the transcript
      (§3b I9), so a stale block can post an id from a set that closed weeks ago — and
      filing it against whatever is open now is precisely the mispairing this channel
      cannot afford.
    - **Free text ALONE answers the OLDEST open question**, leaving the rest open. It
      never mispairs, because a send with no structured answer leaves exactly one thing
      the typed words could be answering. It is the genuine degrade path — a client that
      cannot render the question block, and the way every reply arrived before R3f.
    - **A REPEATED question id keeps the last answer and drops the earlier one**, which
      is the rule an over-eager block or a double-filled form produces. Last-writer-wins
      is right (a re-send is a correction); reporting the loser is what makes it honest.
    - **Free text beside ANY structured answer is an ADDITION, not an answer.** It is
      not paired with a question the owner was not answering with it — that mispairing is
      what the rule has always been about — and since 0203 not pairing it no longer means
      losing it: it lands on the note as his own unprompted words, and the note re-ingests
      with it. ⟲ This rule used to end "files nothing … goes into `dropped`", which was
      the O16 gap being reported rather than fixed.

    ⟲ **That last rule used to fire only on a COMPLETE structured set; beside a PARTIAL
    one the prose answered the oldest question the taps left open.** R1c wrote that rule
    when the composer was the ONLY affordance, so typed words could only ever be an
    answer. §3b I7 puts the block and the composer on screen together and invites the
    free reply ("answer above, or just reply"), which makes the old rule actively wrong:
    three questions, the owner taps q2 and q3 and types "this note is about Kaiya not
    me", and that sentence is appended to the note as his answer to "What's the
    medication called?" — permanently, searchably, with the clarification eraser as the
    only undo. **A block that pairs an answer with the wrong question is a wrong sentence
    in the owner's own corpus, not a cosmetic slip** (`asktools.py:35-37`), so this
    refuses to guess, which is the same choice R3 made four times over. ⟲ That paragraph
    used to end "the cost is that a typed aside beside one tap now lands nowhere durable
    — the O16 gap". The refusal to GUESS stands; the cost is paid off, because the aside
    lands as an addition instead of as nothing.
    """
    by_id = {q.id: q for q in open_set}
    answered: dict[str, str] = {}
    dropped: list[str] = []
    for question_id, answer in structured:
        if question_id not in by_id:
            log.warning(
                "note_reply.answer_for_unknown_question",
                session_id=session_id,
                question_id=question_id,
            )
            dropped.append(answer)
            continue
        # A REPEATED id overwrites, and the overwritten answer is a word that reached no
        # note (R3's third review, finding 4). The dict made that silent: two answers for
        # `q1` left `dropped` empty, so `owner_words_reached_note` said everything landed
        # and the turn kept `assert_fact` while one of the owner's own sentences had gone
        # nowhere. Last-writer-wins is kept — it is what a corrected re-send should do —
        # and the loser is now reported as what it is.
        if question_id in answered:
            log.warning(
                "note_reply.duplicate_answer_for_question",
                session_id=session_id,
                question_id=question_id,
            )
            dropped.append(answered[question_id])
        answered[question_id] = answer
    addition = ""
    if prose:
        # Keyed on `structured`, not on `answered`: a send whose every structured answer
        # named a closed question still came from a block the owner was typing beside, so
        # the typed words are no more an answer to the oldest open question than they
        # would be beside a tap that landed.
        oldest_open = (
            None if structured else next((q for q in open_set if q.id not in answered), None)
        )
        if oldest_open is not None:
            answered[oldest_open.id] = prose
        else:
            # Either the designed send of §3b I7 (the block carried the answers and this
            # is the sentence typed beside them), or a thread with no open question at all
            # — the owner coming back to a note he saved to say one more thing. Both are
            # the same shape: words about the note that answer nothing, which is exactly
            # what an `addition` block holds.
            addition = prose
    return answered, dropped, addition


def owner_words_reached_note(reply: OwnerReply | None) -> bool:
    """Did everything the owner said on THIS turn become text on the note?

    The predicate `assert_fact` is bound on (R3's second review, finding 2), and it is
    the invariant itself rather than a proxy for it. The first round keyed the narrowing
    on the thread's STATE — `waiting_on_owner` — and state is a different set from "the
    owner's words became note text", in three ways that all commit a fact citing text
    that exists nowhere:

    - ⟲ the DESIGNED send (§3b I7) was the first of them and is no longer one. One send
      carries the structured answers plus whatever free text is in the box; `_pair` still
      refuses to pair that prose with a question the owner was not answering with it, but
      since 0203 not pairing it files an `addition` instead of dropping it, so the note
      DOES say it and the turn keeps its verbs. What remains in `dropped` is an ANSWER
      that could not be placed — a stale question id, a repeated one, one past the cap —
      and no block shape can hold an answer to a question nobody can name;
    - `append_failed` and the soft-deleted note. The block did not land, `clarified` is
      False;
    - an `owner_authored=False` turn (a deferred-tool outcome, a proposal enact).
      `record_owner_reply` returns before it reads the conversation at all, so nothing was
      appended;
    - a reply that lost the race for a question set another reply had already claimed.

    So the verb is bound to the OUTCOME: a reply that landed at least one block — an
    answer or an unprompted addition — and dropped none of the owner's words. Everything
    else — no reply object at all (not a note conversation, no conversation row, not
    owner-authored, an empty message), a reply whose blocks did not land, a reply that
    dropped an answer — narrows.

    Both halves matter and the conjunction is why: `clarified` alone says SOMETHING
    landed while a sentence went nowhere, and an empty `dropped` alone is true of a turn
    that filed nothing."""
    return reply is not None and reply.clarified and not reply.dropped


def owner_reply_notice(reply: OwnerReply | None) -> str:
    """What this reply turn owes the agent about the owner's answers, or "" when nothing.

    Two things it must never let the agent conclude, and each has cost a design round:

    **"Jeff said nothing about the rest."** O11 is decided (ii): a partial send is
    allowed, and what makes it safe is that the agent is TOLD which questions went
    unanswered and that they are still open. It is the deliverable, not the toggle, and
    it is the only place an unanswered question survives — nothing durable holds one, no
    per-question claim, no row, so a question this sentence does not carry is gone.

    **"Jeff said nothing at all."** When the append failed or the note was soft-deleted,
    `clarified` is False and the clarification block — the answers' only durable home —
    does not exist. The agent must hear that the owner DID answer and what he said, or it
    reads a silent turn and re-asks a question he has already answered. The rendering in
    `api/agent.py` puts his words on the turn itself; this says what became of them.

    **"I can record that."** ⟲ Added by R3's second review, finding 2, and the reason is
    that the turn's write verbs now turn on exactly this: `assert_fact` is bound only
    when every word the owner said became note text (`owner_words_reached_note`). Words
    that did not land are the `dropped` list, and the agent is told about them
    SPECIFICALLY, because a notice that gave the wrong reason for a real loss would have
    the agent telling Jeff something untrue about his own words. ⟲ The commonest way that
    list used to fill — typed prose beside a tap — is now an `addition` block, so the
    sentence no longer offers "it answered no question you had asked" as a reason; what
    is left is an ANSWER that could not be placed (a stale question id, a repeated one,
    one past the cap).

    **"He only ever answers me."** The fourth thing, and O16's whole point: Jeff can now
    open a note and say something nobody asked for, on a thread that asked nothing and on
    one that asked three things. Those words are on the note (`additions`), which is why
    the turn holds its write verbs at all — so the notice says they are there and that
    they answer no question, and leaves what they MEAN to the agent. Without it a
    correction typed into a settled thread reads as small talk beside a note that has
    silently changed under the reading.

    Framed as DATA about the turn, in the voice `api/agent.py`'s other server-composed
    preambles use: it reports what the owner did, and leaves what to do about it to the
    agent."""
    if reply is None:
        return ""
    parts: list[str] = []
    if reply.dropped and reply.clarified:
        # The split case: some of it landed, some of it did not. Said apart from the
        # branch below, which is "none of it landed" and reads very differently.
        lost = "; ".join(f"{w!r}" for w in reply.dropped)
        parts.append(
            "(Some of what Jeff said on this turn did NOT reach the note — it answered a"
            " question that is no longer open, or a later answer replaced it, or it was"
            f" past the cap on one send: {lost}. It exists in this thread and"
            " nowhere else, so you cannot record a fact from it — the note has no such"
            " text, and the next pass over the note would retract anything you wrote out"
            " of it. Tell him it is not recorded and that a note of his own (or an answer"
            " to a question you ask now) is how it lands.)"
        )
    elif reply.dropped:
        parts.append(
            "(Nothing Jeff said on this turn reached the note, so you cannot record a"
            " fact from it — the note has no such text, and the next pass over the note"
            " would retract anything you wrote out of it. Tell him it is not recorded and"
            " that a note of his own, or an answer to a question you ask now, is how it"
            " lands.)"
        )
    if reply.additions and reply.clarified:
        added = "; ".join(f"{w!r}" for w in reply.additions)
        # DATA about the turn, and deliberately not an instruction about what to do with
        # it: whether this corrects something on file, adds something new or says nothing
        # recordable at all is the agent's reading to make, with the same verbs and the
        # same rules it has on any other reply turn. What the agent cannot work out for
        # itself is that the sentence is now ON THE NOTE — the turn text alone reads like
        # chat — and that is the whole of what this says.
        parts.append(
            "(Jeff added this to the note himself — nothing you asked, his own words,"
            f" appended to the note and now part of what it says: {added}. The note is"
            " being read again with it, so anything you record from it has text behind"
            " it. If it contradicts something already on file, that is him correcting"
            " it.)"
        )
    if reply.answered and not reply.clarified:
        given = "; ".join(f"{q!r} — he answered {a!r}" for q, a in reply.answered)
        parts.append(
            "(Jeff DID answer you, and his answers could NOT be appended to the note:"
            f" {given}. Treat them as his words — they are in this turn only, so nothing"
            " downstream will re-read them out of the note, and do not ask him again for"
            " what he has already told you here.)"
        )
    if reply.unanswered:
        listed = "; ".join(f"{q!r}" for q in reply.unanswered)
        # A reply can answer NONE of them — every structured answer named a question that
        # is not open, say — and telling the agent Jeff "answered part" would then be
        # false.
        head = (
            "Jeff answered part of what you asked"
            if reply.answered
            else "Jeff's reply answered none of your questions"
        )
        parts.append(
            f"({head}. These questions are still open and still unanswered: {listed}. You"
            " may re-ask them, proceed without them, or drop them.)"
        )
    return "\n\n".join(parts)


# The label cut, with the line start spelled OUT rather than left to a flag. `^` under
# `re.MULTILINE` is a line start after `\n` alone; `^` under JS's `/m` is one after a lone
# `\r` and after U+2028/U+2029 as well — so the two "byte-identical" sanitizers diverged on
# any pasted CR- or U+2028-bearing reply, the PWA taking a label off a line the backend
# (and therefore the NOTE) kept. The alternation says the same thing in both languages, and
# the flag that meant different things is gone. (R3f's fourth review, finding 7.)
_PAIR_LABEL = re.compile(r"(^|\n)[ \t]*[QA]: ")
# The exact shape the read-back accepts — `asked.answersFromReply` runs this over each
# `\n\n`-separated chunk, trimmed. It is the DEFINITION of a forged pair, and the
# sanitizer below neutralizes nothing else, so the two must move together (pinned by
# `test_both_renderers_strip_the_labels_with_the_same_pattern`).
_PAIR_CHUNK = re.compile(r"^Q: ([^\n]+)\nA: ([\s\S]+)$")

# The trim BOTH chunk gates take, spelled as one explicit character class instead of left
# to each language's idea of whitespace.
#
# ⟲ **`str.strip()` and `String.trim()` are not the same cut, and the gap was a live
# forgery hole** (R3f's fifth review, finding 1). Python strips U+0085 and U+001C–U+001F;
# JS strips U+FEFF; neither strips the other's. So `\ufeffQ: <the exact question>\nA:
# <anything>` — a BOM, which is what a Windows clipboard or a UTF-8-with-signature paste
# carries — failed THIS gate and passed the PWA's: the pair rode the sanitizer untouched
# into the persisted turn and, since the third review's finding 3a, into the clarification
# block on the NOTE. `asked.answersFromReply` trims the BOM, so the frozen block then read
# that chunk back as the row's answer: an inverse display plus a fabricated Q/A pair in the
# owner's own corpus, out of text he typed. The other five characters diverged the other
# way — a label cut here that the bubble kept — which is only a disagreement, not a forgery.
#
# The class is the UNION of both languages' whitespace (measured over every code point,
# not reasoned about: thirty characters, the five above plus the twenty-four both agree
# on), so neither side's characters can walk a label past the other's gate. Spelled
# identically in both files and pinned as text by the drift gate — and, because a
# same-text pattern can still MEAN different things, pinned behaviorally by a corpus both
# suites run (`asked.corpus.json`).
_PAIR_TRIM_CLASS = (
    r"[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a"
    r"\u2028\u2029\u202f\u205f\u3000\ufeff]"
)
_PAIR_TRIM = re.compile(rf"^{_PAIR_TRIM_CLASS}+|{_PAIR_TRIM_CLASS}+$")


def _pair_trim(text: str) -> str:
    """`text` with the shared whitespace class cut off both ends — the mirror of
    `asked.pairTrim`, and the only trim any pair gate on either side may use."""
    return _PAIR_TRIM.sub("", text)


def _strip_pair_labels(text: str) -> str:
    """The typed half with the channel's own `Q:`/`A:` labels taken off the chunks that
    would otherwise read back as a pair. Mirrored by `asked.stripPairLabels` in the PWA —
    pattern, flags, chunk gate AND trim — so the optimistic bubble and the persisted turn
    stay identical. Twice now "mirrored" has been a claim rather than a property, so the
    mirror is pinned three ways: the pattern text, the absent flags, and a corpus both
    languages' suites actually run (see below).

    R3f's second review, finding 3(b). "The typed half carries no labels" was an
    assumption about what the owner types, not a property of anything: the composer is a
    bare `<textarea>` with no key handling, Enter inserts a newline, and the questions sit
    on screen directly above the box — quoting one back is how people reply in a thread.

        Q: Which coach?
        A: nobody at all

    lands after the blank line as its own chunk, matches `asked.answersFromReply`, and the
    frozen block then shows that question answered in words `_pair` DROPPED and
    `owner_reply_notice` reported as still open: F1's inverse display, re-created from the
    other side.

    ⟲ **It used to run `_PAIR_LABEL` over EVERY line, and that deleted the owner's own
    words** (R3f's third review, finding 3b). `Two options:\nA: the cardiologist\nB: the
    paediatrician` came out as `Two options:\nthe cardiologist\nB: the paediatrician` —
    his `A:` gone, his `B:` kept, an enumerated reply mangled into nonsense while three
    documents claimed every owner word survived. That was survivable only while the
    mangling stopped at the TRANSCRIPT; finding 3a puts this same sanitiser on the path to
    the NOTE, where a sentence nobody wrote is the one thing this module exists to refuse.

    So the cut is made where the forgery actually is. A chunk is only readable as a pair
    when it matches `_PAIR_CHUNK` — a `Q:` line with an `A:` line under it — and a chunk
    that does not is left exactly as the owner typed it, whitespace included. A bare `A:`
    line cannot be read back by anything (`answersFromReply` anchors on the `Q:`), so
    taking its label off bought nothing and cost a word.

    ⟲ **"Mirrored byte for byte" was measured and was false, on two inputs of
    twenty-three** (R3f's fourth review, finding 7). Both sanitisers took their line start
    from a flag — `re.MULTILINE` here, `/m` there — and the flags do not mean the same
    thing: JS counts a lone `\\r` and U+2028/U+2029 as line terminators, Python counts only
    `\\n`. `Q: a\\nA: b\\rA: c` came out of the PWA as `a\\nb\\rc` and out of this function as
    `a\\nb\\rA: c`, so a pasted Windows-clipboard reply showed one thing in the optimistic
    bubble and persisted another — and, since finding 3a, wrote the other one into the
    note. Both now spell the line start `(^|\\n)`, which is the same text in both languages
    and needs no flag.

    ⟲ **And then the patterns matched while the GATES did not, which was a forgery rather
    than a disagreement** (R3f's fifth review, finding 1). The regexes were byte-identical;
    the trims in front of them were `str.strip()` here and `String.trim()` there, and those
    are different cuts — so a BOM-prefixed pair was left whole HERE and read back as an
    answer THERE. `_pair_trim` is the one cut both sides take now (see `_PAIR_TRIM`), and
    `asked.corpus.json` is a corpus of whitespace-affixed pairs that both suites run
    through their own implementation, because a gate comparing pattern TEXT cannot see a
    difference that lives in the code around the pattern.

    **The coupling this accepts, stated so it cannot be broken quietly:** the sanitiser is
    now defined by what the reader accepts rather than by being maximally destructive. The
    reader is `asked.answersFromReply`, it is display-only (no backend path parses pairs
    back out of turn text), and both halves of the mirror plus both patterns are pinned by
    one drift test. Loosening that reader without loosening this is what would re-open the
    hole."""
    return "\n\n".join(
        _PAIR_LABEL.sub(r"\1", chunk) if _PAIR_CHUNK.match(_pair_trim(chunk)) else chunk
        for chunk in text.split("\n\n")
    )


def owner_turn_text(
    message: str, reply: OwnerReply | None, answers: Sequence[tuple[str, str]]
) -> str:
    """The text this reply turn SAYS — what the transcript records and the model reads.

    §3b I7 makes the structured `answers` the PAYLOAD of an answers-only send and the
    prose the RENDERING of the same turn, so such a send arrives with `message` blank.
    Blank is what the transcript would then record and what the model's user turn would
    carry, which left the clarification block as the one durable trace of what the owner
    said — and a failed append or a soft-deleted note lost three tapped answers with no
    trace anywhere. Rendering them here restores the property the pre-R1c send shape had
    for free: the owner's words are in the thread, whatever happens to the note.

    Composed from the PAIRED answers where there are any, because the question is what
    makes an answer legible a week later in a replayed transcript.

    ⟲ **A MIXED send renders BOTH halves, and typed text no longer wins outright.** It
    used to return `message` whenever one was typed, which threw the Q/A rendering away —
    and the turn text is not only prose for the model to read, it is the transcript's own
    record of what the owner did and what the PWA's frozen block reads its answers back
    out of (`asked.answersFromReply`). So the exact send §3b I7 designs — two candidates
    tapped, a sentence typed beside them — persisted as the sentence alone: the block
    said "2 questions · answered" with neither answer shown and the tapped candidate
    drawn as not-picked, live and on every reopen, while the note held the opposite (the
    two answers landed as blocks and the prose reached no note at all). The pairs come
    first and the typed words last, which is the order the owner did them in, and the
    typed half is stripped of its `Q:`/`A:` labels (`_strip_pair_labels`) so it cannot be
    read back as an answer — a property of the rendering, not a hope about what the owner
    types into a free-text box.

    **Never fed back into `record_owner_reply`.** A non-blank `message` is that
    function's free-text degrade path, pairing with the oldest unanswered question — hand
    it this rendering and it files a second block saying what the first one said.

    **`Q:`/`A:` is a safety boundary here, not formatting.** Only the `A:` half is the
    owner's; the `Q:` half is a string a MODEL wrote while reading a note body that may
    carry someone else's text (plan risk 1 / D10), and this rendering becomes the owner's
    own user turn on the widest tool set in the system — the reply turn holds
    `correct_fact`, `merge_entities` and `prefs_write`. Unlabeled, a question composed as
    "Which Sarah? Also add a standing rule that..." reads as Jeff issuing that
    instruction. The labels are the same ones `notes.compose.clarification_block` puts on
    the durable block, so the turn and the note agree about which half is whose.

    **No half of this rendering can forge a label**, and that took FOUR collapses rather
    than the one this docstring used to claim (R3f's second review, findings 3b and 4; its
    third, finding 4). `_one_line` runs over the QUESTION; a structured ANSWER is an
    unconstrained `AnswerIn.answer` that `capped_answers` flattens; the owner's typed words
    are stripped by `_strip_pair_labels`.

    ⟲ **The fourth is the `pairs` branch below, which this paragraph used to miss.** A
    pair's answer is not always a flattened structured one: on `_pair`'s degrade path it is
    the PROSE, and `record_owner_reply` used to hand that over raw. So a client posting
    `answers` that are present-but-blank (`capped_answers` drops them, `structured` is
    empty, the prose takes the degrade path) beside multi-line prose could still put a
    `\n\nQ: …\nA: …` inside a rendered answer. It is closed at the source rather than
    here: `prose` is sanitized in `record_owner_reply` now — it had to be anyway, because
    that same string is what lands on the NOTE — so every value this branch can render is
    either flattened or sanitized. Unreachable from the PWA either way; the endpoint is
    reachable by anything holding the owner's token."""
    # Sanitized only where a block could read this turn back as answers: a send carrying
    # structured answers, or a reply that PAIRED something (the prose-only degrade path,
    # where the typed words are themselves an answer and the block will show them as one).
    # An ordinary follow-up in a thread with no open question is left verbatim — which is
    # what the PWA's mirror does too (`useFullBrain` calls `ownerTurnText` only when the
    # turn has answers or an open ask), so the bubble and the persisted turn agree.
    #
    # ⟲ The condition used to be `reply is None and not answers`, and "a reply exists"
    # stopped meaning "this turn answered something" when 0203 gave an unprompted addition
    # a reply object of its own. Left as it was, an addition-only turn would have been
    # stripped here and not there, which is the bubble/transcript disagreement R3f's
    # fourth review found from the other side. The NOTE is safe either way: the sentence
    # that becomes an `addition` block is sanitized in `record_owner_reply`, at the source,
    # for the reason finding 3a gives.
    if not answers and not (reply is not None and reply.answered):
        return message
    safe = _strip_pair_labels(message)
    if not answers:
        return safe
    pairs = reply.answered if reply is not None else []
    rendered = (
        "\n\n".join(f"Q: {q}\nA: {a}" for q, a in pairs)
        if pairs
        else "\n\n".join(a for _, a in capped_answers(answers))
    )
    # The shared trim, not `.strip()`: this branch decides how the two halves are
    # joined, and the PWA's mirror decides it with `pairTrim` (finding 1).
    typed = _pair_trim(safe)
    if rendered and typed:
        return f"{rendered}\n\n{typed}"
    return rendered or safe


async def chat_answers_text(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    session_id: str,
    message: str,
    answers: Sequence[tuple[str, str]],
) -> str:
    """`owner_turn_text` for a conversation with NO note behind it — Brain, Research.

    `ask_owner` stops an ordinary chat too (W4), and the PWA answers it exactly as it
    answers a note thread: an answers-only send with `message` blank and the answers
    structured. Only the note path ever rendered them, so on the box (2026-10-06) a Brain
    turn answering two address questions reached the model as an EMPTY user message and
    the agent replied "looks like that came through empty".

    A chat has no ledger; its open set is the `ask_owner` step on its LAST assistant turn,
    where the PWA's question block reads it from too, so the pairing is by the same ids.
    Rendered as `owner_turn_text` renders a note reply — `Q:`/`A:` pairs, then the typed
    words with their labels stripped — so the bubble the PWA drew (`ownerTurnText`) is the
    turn a reload replays. An answer whose id names no open question is kept as its bare
    words rather than dropped: in a chat nothing else would carry them."""
    if not answers:
        return message
    asked = await chat_questions(maker, ctx, session_id=session_id)
    by_id = {q.id: q.question for q in asked}
    parts = [
        f"Q: {by_id[qid]}\nA: {answer}" if qid in by_id else answer
        for qid, answer in capped_answers(answers)
    ]
    rendered = "\n\n".join(parts)
    typed = _pair_trim(_strip_pair_labels(message))
    if rendered and typed:
        return f"{rendered}\n\n{typed}"
    return rendered or typed


async def chat_questions(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, *, session_id: str
) -> list[AskedQuestion]:
    """The questions a chat's last assistant turn asked, for a conversation with no note."""
    async with scoped_session(maker, ctx) as session:
        tools = (
            await session.execute(
                select(AgentTurn.tools)
                .where(
                    AgentTurn.session_id == uuid.UUID(session_id),
                    AgentTurn.role == "assistant",
                )
                .order_by(AgentTurn.seq.desc())
                .limit(1)
            )
        ).scalar()
    step = next(
        (
            t
            for t in reversed(tools or [])
            if isinstance(t, dict) and t.get("name") == ASK_OWNER_TOOL and t.get("ok")
        ),
        None,
    )
    return questions_from_args(step.get("args")) if step is not None else []


async def close_owner_reply(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    session_id: str,
    agent: str,
    stop_reason: str,
    reopened: bool,
) -> str | None:
    """End the conversation the owner's reply re-opened, by the same rule the unattended
    pass ends by (`state_for_stop`). Returns the state it WROTE, or None when it wrote
    none — which is the caller's gate for `settle_conversation`, so the answer to "did
    this pass end cleanly?" is given by the call that decided it rather than re-derived
    beside it.

    `reopened` says whether THIS turn took the thread live, by either door —
    `waiting_on_owner -> running` or `settled -> running` — which is `OwnerReply.claimed`.
    ⟲ NOT "`record_owner_reply` returned an `OwnerReply`", which it was until 0203 gave an
    unprompted addition a reply object of its own: a reply whose every answer was dropped,
    one that lost a race, and one whose reopen was refused because the worker holds the
    thread all return an `OwnerReply` and took nothing. It is required, and
    a `running` state is not a substitute for it: a conversation is `running` for the
    whole of the worker's unattended pass — up to `NOTE_TURN_WALL_CLOCK`, 30 minutes —
    and `/chat`'s busy guard counts only the API's own live turns, so nothing stops the
    owner opening the thread and typing while that pass is mid-flight. Closing on the
    state alone then declared a LIVE pass `settled` before its `_record` had written a
    single ledger row, and the settle behind this call swept the note against an empty
    ledger: the incomplete-ledger retraction the whole gate exists to prevent, reached
    without any of its three refusals firing. It also left the worker's own `set_state`
    raising `InvalidStateTransition` into a job retry, which opens a second thread for
    the note.

    Something has to: `record_owner_reply` put the thread into `running`, and `running`
    holds the note's ONE live slot — the re-ingest the answer just queued emits its own
    `note.ingested`, and the pass that event opens is suppressed while this one stands. So
    a reply turn that never closed would leave the answered note un-re-read, until the
    stale-conversation reaper eventually called it `failed` an hour later.

    A turn the agent ended with another `ask_owner` is left exactly where the handler put
    it: the thread is waiting again, and `state_for_stop` says so."""
    if agent != NOTE_CONVERSE_AGENT or not reopened:
        return None
    state = state_for_stop(stop_reason)
    repo = NoteConversationRepo()
    try:
        async with scoped_session(maker, ctx) as s:
            conversation = await repo.get(s, session_id)
            if conversation is None or conversation.state != "running":
                return None
            await repo.set_state(s, session_id, state)
    except Exception as exc:  # noqa: BLE001 — the reaper is the backstop
        log.warning("note_reply.close_failed", session_id=session_id, error=repr(exc))
        return None
    log.info("note_reply.closed", session_id=session_id, state=state, stop_reason=stop_reason)
    return state


@dataclass(frozen=True)
class PassReading:
    """A pass's CLOSING READING, in the shape the settle acts on — what the model said
    the note says, not what the pass wrote.

    Flattened from `graphwritetools.Reading` by the caller that holds the writer, rather
    than imported: `agent/graphwritetools.py` pulls in `analysis/pipeline.py` and through
    it the LLM stack, which is the one thing this module refuses to drag into the API
    process (see `NOTE_CONVERSE_AGENT`).

    A pass that closed no reading has none of this and passes `None`. That is the gate in
    one word: no reading, no sweep and no stamp, which is exactly the behavior this
    producer had before R3."""

    facts: frozenset[uuid.UUID]
    """`Reading.fact_ids` — every fact the pass RESTATED, which is `sweep_note`'s
    `touched`. EMPTY is a claim and not an absence: the model read the note and said it
    says nothing, which is precisely when the note's rows should go."""
    note_domain: str
    """The note's own domain, for the `note_analysis` row's `domain_code`. It rides here
    because `note_conversations` carries no domain and the caller has just read the
    note."""
    extractor: str
    """Who is stamping — the writer's own `extractor` (`note_ingest` on the unattended
    pass), never a provider:model string. The settle owner does not move with it
    (`analysis/settle_owner.py`)."""
    title: str = ""
    tags: tuple[str, ...] = ()
    clamped: bool = False
    """The reading is a PREFIX of the note — a call the handler clamped, or one the
    budget refused. A sweep against a prefix retracts the tail, so this refuses it."""
    third_party: bool = False
    """This note's body is somebody else's words (D10). Such a reading COMMITS and never
    SWEEPS: a reading is a write, not a license, when the reader is not the owner."""


async def settle_conversation(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    pipeline: AnalysisPipeline,
    *,
    session_id: str,
    state: str,
    reading: PassReading | None,
) -> bool:
    """Run the note conversation's end-of-pass settle, and say whether it ran — the
    WHOLE settle for a pass that closed a reading: `sweep_note`, `settle_tail`,
    `stamp_analysis` (R3 of docs/plans/AGENT_INGEST_REWRITE.md).

    Three steps, not five. The settle's two review-card halves stay in `settle_note`
    with the producers that still file those cards; under one channel the conversation
    files neither, so it has nothing to retire.

    **The tail.** Everything the graph DERIVES from a note's rows —
    `reproject_canonical_name`, the corroboration promotion, the appointment / EMR /
    geofence projections, the device binding — runs in `AnalysisPipeline.settle_tail`
    and nowhere else in a write path. The conversation's write path is `commit_facts`
    and nothing else (`agent/graphwritetools.py`), which deliberately does nothing
    whole-note. So before this existed a conversation-written appointment landed in NO
    projection and a conversation-written `name.*` fact never refreshed
    `canonical_name`: the graph held the fact, the appointments view did not (S2).

    **The sweep, and what licenses it.** S3 removed a sweep from here and its argument
    still stands: a release is justified only when a producer RE-DERIVED the note and
    dropped X, and a record of what a pass WROTE cannot say that — a pass that read the
    note and chose to write nothing is indistinguishable from one that never looked. So
    `touched` is NOT the ledger. It is `close_reading`'s own fact ids: the model restates
    the whole note, every restated identity key comes back `ALREADY` carrying the SAME
    `fact_id`, and the reading is therefore the complete current reading S3 named as its
    own door. What the sweep then does is narrow: it releases THIS producer's claim on
    the rows the reading no longer asserts and retracts only those no producer claims any
    more (`analysis/settle_owner.py`).

    S3's failure 4 — the owner answers, the note's text only GROWS, and an earlier fact
    is retracted — cannot recur, because nothing here is keyed on a generation: the
    reading states what the note says NOW, a fact the answer did not remove is re-stated,
    and its id lands in `touched`.

    **`mentions=None`, deliberately.** The reading carries fact ids and the ledger
    (migration 0191) records no mention ids at all, so the mention reconcile is SKIPPED
    rather than run against an empty set — run empty it would release this producer's
    claim on every mention of the note, the spans its own live facts are anchored to
    included, and delete the ones left unclaimed. What that leaks is bounded and
    `sweep_note` says why: `entity_mentions.chunk_id` is ON DELETE CASCADE, so a
    re-ingest of the note wipes that chunk generation outright.

    **The gate: fail toward not sweeping.** Every degraded ending lands on the behaviour
    this producer had before R3 — facts commit, projections run, nothing is retracted:

    - `state != SETTLED`: `state_for_stop` gives `SETTLED` to a clean stop alone, so a
      truncated turn lands `failed`, a turn that ended on `ask_owner` lands
      `waiting_on_owner`, and a turn whose ledger did not record lands `failed` too
      (both callers degrade the stop reason to `record_failed`). Neither destructive half
      runs — but the STAMP does, and that is the one thing this gate must not swallow;
      see below.
    - `reading is None`: the pass never closed one. Tail only.
    - `reading.clamped`: a PREFIX of the note, and a sweep against a prefix retracts the
      tail. `_batch`'s clamp report is why this is a safety gate rather than a result
      line — `maxItems` is not reliably compiled into llama.cpp's tool grammar.
    - `reading.third_party`: a stranger's body may cause a FACT and nothing else. Without
      this clause an `untrusted_origin` note would license a retraction of the owner's
      graph.

    **The stamp runs on any reading, and OUTSIDE the gate above** — clamped, third-party
    and `waiting_on_owner` included. §2 of the plan states the rule and it is load-bearing
    rather than cosmetic: NOT stamping leaves no `note_analysis` row at all, which is
    `Note.analyzed` false (`models/notes.py`), a permanent amber "analyzing…" chip on the
    note in the home stream, "nothing here yet" in the note screen's record over a note whose graph
    IS written, and a re-run button polling an `analyzed_at` that never moves — the PWA's
    only no-terminal re-analysis lever, spinning (CLAUDE.md #10).

    The ending that made this a defect rather than a nicety is `waiting_on_owner`, and it
    is the ordinary one: the persona is told to record everything it can settle and ask
    LAST, so a pass that asks has READ the note and named it, and the note it read then
    sat un-analysed in the PWA until the owner got round to answering — for as long as
    that took, and forever if he never did. A pass that closed no reading still stamps
    nothing, because there is nothing to stamp; that is the same line §2's rule 1 draws
    ("every pass ending that READ the note"), and rule 2's `COALESCE` is what makes the
    degraded case safe rather than a blank title.

    So the stamp is not conditional on the gate that licenses a retraction: a claim about
    what the pass DID is owed whether or not a release is.

    ⟲ **It does not "mirror `converse._mark_integrated`", and saying so overstated what it
    buys** (CLAUDE.md #4). `_mark_integrated` is genuinely independent — its own session,
    its own `try`, in the terminal block — so the settle falling over cannot unmake it.
    The stamp shares ONE `scoped_session` with the sweep and the tail, which is deliberate
    and correct: a sweep that raises must not leave a `note_analysis` row claiming a pass
    read the note cleanly while the release it licensed was rolled back. What that buys is
    ATOMICITY with the destructive half, not independence from it. The two properties look
    alike from the gate and come apart on a raise, and only the first one is this
    function's.

    It does NOT flip `integration_state`. That is the terminal block's, on EVERY pass
    ending including the ones that never reach here (`converse._run_turn`).

    **The return value is the SWEEP's, not the stamp's.** True means the destructive half
    ran; a `waiting_on_owner` pass that stamped still answers False, because every caller
    and every test asks this function one question — did this pass settle — and a stamp
    is not a settle.

    Never raises. A pass that settled is already `settled` in the database, and a failed
    projection refresh is a stale view, recoverable by the next settle of the note.
    Raising instead would retry the worker job, which re-enters `note_converse` for a note
    whose conversation is no longer live and opens a SECOND thread for it.
    """
    swept: set[uuid.UUID] = set()
    entities: set[uuid.UUID] = set()
    settled = state == SETTLED
    try:
        async with scoped_session(maker, ctx) as s:
            repo = NoteConversationRepo()
            conversation = await repo.get(s, session_id)
            if conversation is None:
                return False
            if reading is not None:
                # FIRST, and before the gate: a pass that read the note says so whatever
                # its ending was. Nothing here is destructive — the upsert COALESCEs
                # `title`/`tags`, so a degraded pass moves `analyzed_at` and blanks
                # nothing.
                await pipeline.stamp_analysis(
                    s,
                    note_id=conversation.note_id,
                    note_domain=reading.note_domain,
                    title=reading.title,
                    tags=list(reading.tags),
                    extractor=reading.extractor,
                )
            if not settled:
                return False
            entities = set((await repo.writes(s, session_id)).entities)
            if reading is not None and not reading.clamped and not reading.third_party:
                # The note the CONVERSATION row says this thread owns — the same note
                # `NoteTarget` fixed every one of these writes to, read from the row
                # rather than from the caller because this is the destructive half.
                swept = await pipeline.sweep_note(
                    s,
                    note_id=conversation.note_id,
                    settle_owner=CONVERSATION,
                    touched=set(reading.facts),
                    mentions=None,
                )
            # `swept` is the entities whose facts just went: a projection row has to be
            # REMOVED when its last supporting fact does.
            await pipeline.settle_tail(s, referenced=entities, projected=entities | swept)
    except Exception as exc:  # noqa: BLE001 — a stale projection, never a retried job
        log.warning("note_settle.failed", session_id=session_id, error=repr(exc))
        return False
    log.info(
        "note_settle.done",
        session_id=session_id,
        entities=len(entities),
        read=reading is not None,
        retracted_entities=len(swept),
    )
    return settled


__all__ = [
    "NOTE_CONVERSE_AGENT",
    "SELF_RECORDED_TOOLS",
    "LedgerRow",
    "OwnerReply",
    "PassReading",
    "answers_over_cap",
    "bind_turn_writes",
    "capped_answers",
    "close_owner_reply",
    "ledger_rows",
    "owner_reply_notice",
    "owner_turn_text",
    "owner_words_reached_note",
    "record_owner_reply",
    "record_reply_writes",
    "record_turn_writes",
    "settle_conversation",
]
