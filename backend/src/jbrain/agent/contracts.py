"""Shared agent contracts — the wire/sidecar shapes the tracks build against.

Defined once (docs/archive/ASSISTANT_PLAN.md, Wave 0) so the agent loop, the `.tool`
registry, the chat stream, and the PWA agree on a fixed surface: tool permission
classes and the session policy, the `.tool` sidecar frontmatter, citation refs and
tool-result views, and the streaming chat events. Serializable Pydantic models —
several cross the wire to the phone.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# --- Tool permission classes & session policy ------------------------------

PermissionClass = Literal["read", "mutate", "external", "sensitive", "web"]
"""How consequential a tool is; the session policy maps each class to an outcome
(docs/reference/ASSISTANT.md "Session capabilities").

`web` is the jerv sandbox's opt-in, direct-exec class: a tool that runs DIRECTLY
(no egress Proposal) and is reserved for the `jerv` chatbot agent. Most members are
off-box internet reads (`web_search`, `web_fetch`) — jerv holds no knowledge-base
tools, so there is nothing personal in its context to exfiltrate into a query
(docs/reference/ASSISTANT.md "Agent selection", the deliberate, owner-approved exception to
invariant #9).

⟲ **The class is the GATE, not the egress**, and the membership says so: the radio tools
are all `web` and none of them reaches the internet. They are here because the gate is
what they need — opt-in, jerv-only, direct-exec — and because the alternative is worse:
`read` is admitted to every `allow=None` wildcard, so a `read` radio tool would be
handed to the Full Brain curator, which has no radio to hold and no use for a band plan.
An earlier version of this docstring said `current_location` was the one non-internet
member; it has not been since the SDR tools landed.

`current_location` is the subtlest of them: it names the live
position the owner's app shared THIS turn — by default an OFFLINE nearest-city lookup
(no egress, no read of the firewalled location domain: no saved places, no device
stack), escalating to the owner-configured external reverse-geocoder ONLY for an
explicitly requested street address (a direct lookup of just that coordinate). It is
in this class purely for its gate (owner-approved, jerv-only). A `web` tool is opt-in:
the registry never offers it to an agent that did not explicitly allowlist it, so the
Full Brain `curator` never gains web access or this location tool."""

PolicyOutcome = Literal["direct", "staged", "denied"]
"""What a session does with a tool of a given class: run it now, stage it as a
Proposal for owner approval, or refuse it."""

CostClass = Literal["cheap", "standard", "expensive"]

# The default owner policy: reads run within the session's scope; writes and
# sensitive actions stage a Proposal; every off-box call stages an egress Proposal
# (the owner approves the exact payload before it leaves the box — invariant #9);
# nothing is denied outright for the owner.
DEFAULT_OWNER_POLICY: dict[PermissionClass, PolicyOutcome] = {
    "read": "direct",
    "mutate": "staged",
    "sensitive": "staged",
    "external": "staged",
    # The sandboxed web class runs directly — the jerv chatbot's only egress, with
    # no owner data in its context (docs/reference/ASSISTANT.md "Agent selection").
    "web": "direct",
}

# --- .tool sidecar frontmatter ---------------------------------------------

ResponseFormat = Literal["concise", "detailed"]


class ToolSpec(BaseModel):
    """The frontmatter of a `.tool` sidecar (docs/reference/ASSISTANT.md "Tools as .tool
    sidecars"). The prose body — the model-facing description — is loaded beside
    it and is not part of this schema. `version` is CI-guarded and stamped on
    every run the tool participates in, so a behavior change is a deliberate
    migration."""

    model_config = ConfigDict(extra="forbid")

    name: str
    version: int = Field(ge=1)
    # JSON Schema for the tool's arguments, surfaced to the model as the tool's
    # input schema (the same shape the adapter's LlmTool carries).
    params: dict[str, Any]
    # Scopes that may see the tool; empty means every scope. The session offers
    # only in-scope tools (visibility), but RLS at the DB layer is the boundary.
    domains: list[str] = Field(default_factory=list)
    permission: PermissionClass
    mutating: bool = False
    side_effecting: bool = False
    cost_class: CostClass = "cheap"
    response_format: ResponseFormat = "concise"


# --- Citations & tool-result views -----------------------------------------

Domain = Literal["general", "health", "finance", "location"]
Surface = Literal["inline", "sheet", "dialog"]


class FactRef(BaseModel):
    """A pointer-not-copy reference to a fact: a bare id plus a denormalized label
    for render; the hover-card fetches the live row (docs/reference/ASSISTANT.md memory)."""

    kind: Literal["fact"] = "fact"
    fact_id: str
    label: str


class EntityRef(BaseModel):
    kind: Literal["entity"] = "entity"
    entity_id: str
    label: str
    domain: Domain
    # Other surface forms (aka) so the PWA can linkify a name in prose that isn't
    # the canonical label — e.g. "Jeff Hopkins" for an entity canonically "Me".
    aliases: list[str] = Field(default_factory=list)
    # The entity's current-fact statements *as read* (read_entity only) — e.g.
    # "Jeff's birth date is 1986-03-19". Carried so the reflexion grounding verifier
    # can match a claim answered from a fact VALUE ("born in 1986") against the fact
    # text, not just the name/aliases — otherwise an entity-graph answer is falsely
    # flagged "not in your notes". Empty for a find_entity/relate ref (those surface a
    # name only) and for the related-object chips read_entity also returns; the same
    # prose is already in the tool result the PWA shows, so this copies nothing new.
    facts: list[str] = Field(default_factory=list)
    # Whether this ref MINTED the entity or matched one already on file. The write path
    # has always known (`handle.entity.created`) and has always said so to the MODEL
    # ("new entity" / "already known", `graphwritetools._resolved_line`) — and never to
    # the owner, who has no other way to tell. Without it the screen cannot say "I made a
    # new record for Boss" rather than "I matched Boss to the one you already have",
    # which for a note about a new thing is the single most useful sentence available.
    # False for every read ref (`find_entity`/`read_entity`/`relate` never mint).
    created: bool = False
    # The entity's own kind — person, thing, animal, place. NOT `kind` above, which is
    # this ref's DISCRIMINATOR and is always the literal "entity"; two different things
    # that would collide under one name.
    entity_kind: str | None = None


WriteStatus = Literal["written", "replaced", "held"]

# `analysis.pipeline`'s seven write outcomes, reduced to D3's three per-fact states.
# The rung renders from THIS, so the map is the thing that decides whether a fact
# `decide()` refused to make live is shown to the owner as live — the single failure
# `ask_owner.tool` and the persona prompt both exist to surface. Kept as an explicit
# table, not a startswith or a truthiness test, because every silent default here
# defaults in the dangerous direction.
_WRITE_STATUS: dict[str, WriteStatus] = {
    "written": "written",
    "already": "written",  # same identity key and value: live, refreshed in place
    "closed": "written",  # supplied an open interval's end — a change that landed
    "historical": "written",  # recorded as history; a newer value was already on file
    "promoted": "written",  # had been held, now live
    "replaced": "replaced",
    "held": "held",
}


def write_status(outcome: str) -> WriteStatus:
    """D3's per-fact state for one write-path outcome.

    An outcome this table does not know reads as `held`, and that asymmetry is the
    point: calling a live fact held understates what happened and the owner can see it
    is wrong; calling a HELD fact written tells them the graph says something it does
    not, which is the one thing this rung exists to make impossible. A new outcome word
    therefore fails safe until someone adds it here."""
    return _WRITE_STATUS.get(outcome, "held")


class FactWriteRef(BaseModel):
    """One fact row a WRITE tool actually wrote, as the tool reports it back.

    Distinct from `FactRef` (a citation pointer): this says a write LANDED, and it
    carries the domain because that is what the write path decided — the note's
    domain floored by the predicate and ratcheted — not what the model asked for.
    The note conversation's ledger stores these ids as `fact_ids`
    (docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md constraint 6: the whole-note settle
    sweep retracts every non-pinned fact of the note NOT in that set, so an empty one
    is a retraction armed), and the D3 rung renders the whole of this — the state in
    words, the domain in words, the edge, and a supersession's before→after.

    Every field below is REPORTED BY THE WRITE PATH. None of it is the model's account
    of what it asked for, which is what makes the rung a record rather than an echo."""

    fact_id: str
    label: str
    domain: Domain
    # What the write did, in `analysis.pipeline`'s vocabulary (written / already /
    # replaced / held / closed / historical / promoted). A plain string, not a Literal:
    # the write path owns the vocabulary and this model only carries it. Kept beside
    # `status` rather than replaced by it — the reduction is lossy and this is the
    # precise word, which the ledger and a debug read still want.
    outcome: str = "written"
    # D3's three per-fact states, derived from `outcome` by `write_status`. The renderer
    # reads this, so the mapping happens once, here, under test — not in four call sites.
    #
    # REQUIRED, deliberately, and the only required field on this model that has an
    # obvious default. A default of "written" is a silent claim that a fact is live, and
    # an emitter that forgets to set it would make every HELD fact read as written with
    # nothing failing anywhere — which is exactly how the rung shipped in the first
    # place. Pydantic refusing to build the ref is the cheapest possible version of that
    # bug: it is a startup error in the write path, not a lie on the owner's screen.
    status: WriteStatus
    # The graph EDGE, so a write renders in the `predicate → value` form the entity page
    # and the review inbox already use, instead of a second form invented for this rung.
    # Absent when the write path had no edge to report; `label` is the fallback.
    predicate: str | None = None
    qualifier: str | None = None
    value: str | None = None
    # The statement(s) this write superseded, joined as `_write_line` joins them — the
    # "before" half of the shipped diff. Only ever set alongside `status="replaced"`.
    replaced: str | None = None
    # D12: the fact was committed from an ATTACHMENT (a photo, an OCR'd page) rather
    # than the note's own prose. Decided from the provenance of the chunk the fact's
    # quote was attested against, never inferred from the tool name or the model's word.
    from_attachment: bool = False
    # Why the write path held back, or what it noticed while going ahead — the write
    # path's own word (`FactWrite.hold_reason`). `attribute_collision` is the one that
    # matters on screen: the value on file DISAGREED, and this one is live because it is
    # NEWER, not because anything adjudicated between them. The write path says so in the
    # free-text result the MODEL reads; until now it reached the owner nowhere, so a
    # contradicted supersession rendered identically to a clean one. Since a conversation
    # write files no review card, that sentence was his only possible notice and he never
    # got it.
    hold_reason: str | None = None


class NoteRef(BaseModel):
    kind: Literal["note"] = "note"
    note_id: str
    label: str


CitationRef = Annotated[FactRef | EntityRef | NoteRef, Field(discriminator="kind")]


class NoteSource(BaseModel):
    """A note a read tool surfaced this turn, for the response's source cards:
    enough to render (a domain dot + the snippet) and to open it (note_id). Sent
    alongside the tool result so the PWA renders structured cards instead of
    parsing the summary text."""

    note_id: str
    domain: str
    snippet: str


class WebSource(BaseModel):
    """A web page a jerv internet tool reached this turn (a `web_search` hit or a
    `web_fetch` target), for the response's citation chips. The `url` is captured
    from the actual tool call — SearXNG's result row, or the page's final URL after
    redirects — NEVER parsed from the model's prose, so a chip points at a source
    the tool genuinely reached, not a string the model typed (which is how the old
    `【source: …】` prose leaked: a citation with no followable link).

    The PWA renders each as a tappable favicon that opens the page. The favicon is
    fetched and cached ON-BOX and served from a same-origin route (`/agent/favicon`)
    — agent output triggers no render-time external resource load (invariant #9):
    the client only ever talks to our own API, which does the controlled,
    SSRF-guarded, cached fetch from the source host server-side."""

    url: str
    title: str
    # Whether an agent actually OPENED this page and read its full content (a `web_fetch`,
    # a read_artifact, a video/image fetch), as opposed to a source that only surfaced as a
    # `web_search` result row and was never opened. save_report uses this to keep a
    # contents claim ("page X says/omits Y") from citing a page nobody read — a search hit
    # carries only its title+snippet, not the page's text, so it can't back such a claim.
    # Default False so every existing construction and persisted `{url,title}` row is
    # unchanged; only the genuine content-read tools set it True.
    read: bool = False


class ProposalRef(BaseModel):
    """A Proposal a tool staged this turn, for a tappable "Review proposal" chip —
    so the model never has to paste the id into its prose (it surfaces as a
    control routed to the review inbox)."""

    proposal_id: str
    kind: str


class ViewPayload(BaseModel):
    """A tool result's rich UI: a registered first-party component plus data-only
    typed slots (docs/reference/DESIGN.md "Agent tool views"). Never model-authored markup;
    the named component is rendered from a fixed registry, or nothing is."""

    view: str
    surface: Surface = "inline"
    # Validated against the named component's schema downstream (P4.2); a payload
    # that fails its component schema is rejected, not rendered.
    data: dict[str, Any]
    refs: list[CitationRef] = Field(default_factory=list)


# --- Streaming chat events --------------------------------------------------
#
# The `/chat` endpoint emits these to the PWA (P4.5). A discriminated union on
# `type` so the client can switch without guessing.


class TextDelta(BaseModel):
    type: Literal["text_delta"] = "text_delta"
    text: str


class ReasoningDelta(BaseModel):
    """One slice of the model's streamed reasoning trace (gpt-oss/GLM `reasoning_content`).
    The PWA renders these into a collapsible "thinking" disclosure that streams live and
    collapses to "Thought for Ns" once the answer begins. Display/provenance only — never
    part of the answer, the grounding corpus, or exported output."""

    type: Literal["reasoning_delta"] = "reasoning_delta"
    text: str


class ReasoningReclassify(BaseModel):
    """Move the answer's most-recently-streamed tail into the thinking trace.

    The local gpt-oss harmony route sometimes emits a tool-call round's ANALYSIS on the
    `content` channel instead of `reasoning_content` (docs/reference/ASSISTANT.md — the
    `_hide_tool_round_text` case). A tool call is signaled only at the round's END, so the
    loop can't classify that content until then. Rather than withhold the WHOLE round (which
    stalled the final answer into a single lump — the answer never streamed on the local
    route), the loop now streams every content chunk live as a `TextDelta` and, once a round
    turns out to have called a tool, emits this event carrying that round's text so the PWA
    relocates it from the answer bubble into the "thinking" disclosure. `text` is the exact
    run just streamed as answer this round, so the client removes it from the answer tail and
    appends it to the reasoning trace (the persisted transcript ends identical to the old
    buffered classification — only the streaming is now live). The final, non-tool round's
    content is the real answer and is never reclassified."""

    type: Literal["reasoning_reclassify"] = "reasoning_reclassify"
    text: str


class ToolCallDelta(BaseModel):
    """The arguments of the tool call the model is writing now, a slice at a time, so a long
    one (a hand-written page, or a runaway) is seen as it grows instead of the turn going
    quiet. `index` tells the round's calls apart (not an ordinal), `name` its tool ("" until known),
    `text` the raw JSON written since the last delta, `chars` the call's length so far (so a
    client that attached mid-call still shows the true size). Ephemeral: the whole call lands
    as `tool_call` once written, and nothing stores the slices."""

    type: Literal["tool_call_delta"] = "tool_call_delta"
    index: int
    name: str
    text: str
    chars: int


class ToolCallEvent(BaseModel):
    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, Any]


class ToolResultEvent(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    ok: bool
    summary: str
    # How long the handler took. Carried to the client and into the persisted step so a
    # turn's cost is legible after the fact — "which call was the slow one" was previously
    # answerable only from the run's total, which is the sum of everything that happened.
    # Defaulted, so every existing construction and every stored turn without it still load.
    duration_ms: int = 0
    # The one-line ANSWER, for the Worked row's right-hand side — `5.15% · 30yr`,
    # `Decimal('2917.80')`, `Thu 18 Sep, 20:54`. Authored by the handler, because only the
    # handler knows which part of its own result was the answer; a client deriving it would
    # have to parse `summary`, which is model-facing text and free to be long and sectioned.
    # Empty where the row's result is already carried structurally (`sources`, `facts`,
    # `entities`, `web_sources`) and the PWA phrases it from those instead.
    result_brief: str = ""
    # `ok` is False only for the owner's row (`ToolOutput.failed`): the model read a plain
    # result, so a reopened turn must replay it as one, not as an error.
    failed: bool = False
    # Structured notes the tool surfaced (search hits, the note read), for the
    # response's source cards; empty for tools that cite nothing.
    sources: list[NoteSource] = Field(default_factory=list)
    # Web pages a jerv internet tool reached this turn, for the response's favicon
    # citation chips; empty for every non-web tool. Kept separate from `sources`:
    # a web page is not an owner note, and it never feeds the notes-grounding
    # reflexion verifier (jerv is a sandbox with no notes to ground against).
    web_sources: list[WebSource] = Field(default_factory=list)
    # A Proposal the tool staged this turn, surfaced as a "Review proposal" chip.
    proposal: ProposalRef | None = None
    # Entities a tool resolved this turn (find_entity), surfaced as tappable chips.
    entities: list[EntityRef] = Field(default_factory=list)
    # Fact rows a WRITE tool wrote this turn (the note conversation's graph tools).
    # Empty for every read tool. Carried on the event rather than derived from the
    # summary text so the ledger records what LANDED, never what the model asked for.
    facts: list[FactWriteRef] = Field(default_factory=list)
    # The call took only a PREFIX of what it was given — a batch clamped to the tool's
    # per-call cap. D3 makes the step say so out loud, because a short list shown as if
    # it were the whole one is how "I recorded that" becomes false without anything
    # failing. False for every tool that takes no batch.
    truncated: bool = False
    # The arguments AS THE TOOL RECORDED THEM, where those differ from what the model
    # sent — the transcript step's `args` are replaced with these. Only `ask_owner` sets
    # it, and the reason is that it MINTS the question ids server-side (`asktools._asked`)
    # and stores them on the ledger, while the step the PWA reads is the model's raw
    # arguments, which carry no ids at all. The block then offered positional ids
    # (`asked.ts`'s `q${i+1}` fallback) that `clarify._pair` dropped as unknown, so every
    # tapped answer was discarded on every real send. None for every other tool, which
    # leaves its step exactly as it was.
    args: dict[str, Any] | None = None


class ToolViewEvent(BaseModel):
    type: Literal["tool_view"] = "tool_view"
    tool_call_id: str
    view: ViewPayload


class ToolCallPatchEvent(BaseModel):
    """A running tool call's label changed in place (a Coder session's ACP
    `tool_call_update` with a new title, kind or input; CODER_SESSIONS_PLAN §7). `name`
    and `arguments` replace the row's when set; None leaves that part as it was."""

    type: Literal["tool_call_patch"] = "tool_call_patch"
    id: str
    name: str | None = None
    arguments: dict[str, Any] | None = None


class PlanEntry(BaseModel):
    content: str
    status: Literal["pending", "in_progress", "completed"] = "pending"
    priority: Literal["high", "medium", "low"] = "medium"


class PlanEvent(BaseModel):
    """The agent's current plan, whole (a Coder session's ACP `plan` update; each one
    replaces the last). Rendered as the plan card; untrusted sandbox text."""

    type: Literal["plan"] = "plan"
    entries: list[PlanEntry]


class ToolProgressEvent(BaseModel):
    """A progress tick a still-running tool emitted mid-execution. Image generation
    streams ComfyUI's sampling progress + a sharpening preview (`step`/`total` are the
    sampler steps; `preview` is a small base-64 data URI the BACKEND authors for the
    ephemeral frame — invariant #9 forbids the *model* authoring a URL, this is
    app-authored, like the view component's <img> src). A multi-phase tool
    (analyze_video) instead sets `label` to a human phase ("Extracting frames…",
    "Analyzing frame 12/30") and may leave `total` 0. Display-only and EPHEMERAL —
    never persisted to the transcript; the final view is the durable artifact."""

    type: Literal["tool_progress"] = "tool_progress"
    tool_call_id: str
    step: int
    total: int
    preview: str | None = None
    # A human-readable phase for a multi-step tool (None for image gen's step bar).
    label: str | None = None
    # The ORDERED stage names for THIS run, so the progress UI renders the engine's actual
    # phases instead of a hardcoded list — `step` is the 1-based index into it. The briefing
    # engine sends its own (Gather/Read/Write); None keeps the old pipeline's fixed timeline
    # (the frontend falls back to its canonical stage list), so old runs still render.
    phases: list[str] | None = None
    # A writer's draft and thinking, as deltas in order (the briefing writer): each frame adds
    # to what the step has shown, and `restart` clears it first (a repair pass writing again).
    # Deltas, never re-sent snapshots, so the pane streams like a chat turn (DEVELOPMENT.md rule
    # 4). Display-only, ephemeral, never the answer; None where the step writes no text.
    preview_delta: str | None = None
    reasoning_delta: str | None = None
    restart: bool = False


class JobEnqueuedEvent(BaseModel):
    """A long-running tool deferred to the job queue; the turn never blocks."""

    type: Literal["job_enqueued"] = "job_enqueued"
    job_id: str
    summary: str


class UsageEvent(BaseModel):
    """Live context-window accounting, emitted after each model turn (every ReAct
    step) so the PWA can show a "context used" meter that updates as the turn's
    tool chain — and the conversation — grows. `input_tokens` is the prompt the
    model just consumed (the whole conversation + tools fed in this step), so the
    latest event reflects the fullest the context has been; `output_tokens` is what
    that step generated. `context_window` is the resolved model's total window (for
    a local model the gateway's configured `-c`), the meter's denominator. `slot` is the
    pooled-engine role the turn ran in ("interactive" for the chat, "scheduled" for a plan
    step), so the meter can list each slot a chat engaged with its own cap; empty from a
    caller that names none. Display only — never part of the answer."""

    type: Literal["usage"] = "usage"
    input_tokens: int
    output_tokens: int
    context_window: int
    slot: str = ""


class SubagentSpawnedEvent(BaseModel):
    """A sub-agent child launched inside a `spawn_subagent` fan (Wave S2). Emitted as
    the child starts so the in-chat accordion (Wave S3) can render one row per child.
    The BACKEND authors these (the model never does); they are read-only live
    telemetry — EPHEMERAL, never persisted (the durable record is the child
    `agent_session` + its run-log). `tool_call_id` is injected by the loop at emit so
    the row anchors under the spawning tool call; `child_id` keys the row and the
    session-tree surface; `persona` renders as a neutral tag, never a color."""

    type: Literal["subagent_spawned"] = "subagent_spawned"
    tool_call_id: str = ""
    child_id: str
    persona: str
    label: str
    depth: int


class SubagentProgressEvent(BaseModel):
    """A status tick for a running child (Wave S2). v1 children run non-streaming
    (fan-in model A), so `phase` is a coarse working word ("researching") rather than
    token deltas. `tree_spent`/`tree_budget` are the shared-pool snapshot driving the
    in-chat budget meter (Wave S3), updated at each child lifecycle tick. `tree_budget` is
    the CHILDREN'S pool (tree budget minus the root's synthesis reserve) — the ceiling a
    child actually stops at — so the meter fills as children exhaust, not phantom headroom.
    Ephemeral, never persisted."""

    type: Literal["subagent_progress"] = "subagent_progress"
    tool_call_id: str = ""
    child_id: str
    phase: str
    # The child's ReAct step so far (0 at launch); emitted every step so the row shows
    # live movement ("researching · 4 steps") while a non-streaming child works.
    step: int = 0
    tree_spent: int = 0
    tree_budget: int = 0
    # What a builder's running tool reports of itself ("Queued 2nd for a render", "Rendering
    # 40%"), so its lane shows a long render's state; empty between tools (B4c).
    activity: str = ""


class SubagentUsageEvent(BaseModel):
    """A running child's context fill (Wave S3 follow-up): the child loop's per-call usage
    forwarded — tagged by `child_id` — so the fan row shows a live context meter, the
    non-streaming twin of the parent turn's UsageEvent. `used` is the latest model call's
    prompt + output (the fullest the child's context has been); `context_window` is the
    child model's total window. Ephemeral, never persisted."""

    type: Literal["subagent_usage"] = "subagent_usage"
    tool_call_id: str = ""
    child_id: str
    used: int
    context_window: int


class SubagentDeltaEvent(BaseModel):
    """A live token slice from a running child (Wave S3 follow-up): the child's loop
    streams its turns, and each answer/reasoning chunk is forwarded — tagged by
    `child_id` — onto the parent turn's stream, so the in-chat fan can show the child
    *working* (a live mini-transcript) rather than only a step counter. `channel` is
    "answer" (the child's prose) or "reasoning" (its thinking trace). Ephemeral, never
    persisted — the durable record is the child's own transcript + run-log."""

    type: Literal["subagent_delta"] = "subagent_delta"
    tool_call_id: str = ""
    child_id: str
    channel: Literal["answer", "reasoning"] = "answer"
    text: str = ""


class SubagentNoteEvent(BaseModel):
    """A word between jerv and a helper running beside it (owner 2026-12-19, "Jerv and its
    helpers working together"): the helper asked jerv (`question`), reported an interim
    finding (`progress`), messaged another helper (`told`, naming it in `to`), or jerv sent it
    direction (`message`). Tagged by `child_id` so the helper's lane and chat show it.
    Ephemeral, like the other `subagent_*` events."""

    type: Literal["subagent_note"] = "subagent_note"
    tool_call_id: str = ""
    child_id: str
    kind: Literal["question", "progress", "told", "message"]
    text: str
    to: str = ""


class OwnerNoteRead(BaseModel):
    """One mid-turn message, as the turn records it."""

    id: str
    text: str
    # When the owner sent it, and when jerv's turn took it in: unix seconds.
    sent_at: float
    read_at: float
    # Set when it came from another chat instead (`agent/relay_notes.py`): drawn as that
    # chat's bubble, never as the owner's.
    relay: dict[str, Any] | None = None
    # The files the owner attached to it (`id`, `filename`, `media_type`, `size_bytes`), drawn
    # as chips on its bubble.
    files: list[dict[str, Any]] | None = None


class OwnerNoteReadEvent(BaseModel):
    """jerv read what the owner sent mid-turn (`agent/owner_notes.py`): it rode in on the
    result of `tool_call_id`. The PWA turns the waiting bubble into a read one; the step
    keeps the notes, so a reopened chat shows them where jerv read them."""

    type: Literal["owner_note_read"] = "owner_note_read"
    tool_call_id: str
    notes: list[OwnerNoteRead]


class SubagentToolEvent(BaseModel):
    """A tool step a running child took (Wave S3 follow-up): forwarded — tagged by
    `child_id` — onto the parent turn's stream so the fan's child frame shows its work
    like a real session (a live "Worked" list: web_search, web_fetch, …). `arg` is a
    short inline preview (the query / url), `ok` its success. Ephemeral, never
    persisted — the durable record is the child's own run-log."""

    type: Literal["subagent_tool"] = "subagent_tool"
    tool_call_id: str = ""
    child_id: str
    name: str
    arg: str = ""
    ok: bool = True
    # The card the step made (a builder's canvas page, a document), so a working child's
    # chat shows it as it is made (BUILDER_AGENTS_PLAN B3b). Live only: the stored turn
    # keeps the step without it, and the child's own transcript holds the card once it ends.
    view: ViewPayload | None = None


class SubagentDoneEvent(BaseModel):
    """A child finished (Wave S2): `ok` is a clean, substantive answer; otherwise it
    errored or degraded (max_steps / empty). The accordion flips the row to green ✓ /
    rose ✕ and shows `summary` (the child's answer, or its error/truncation note) on
    expand (Wave S3). `tree_spent`/`tree_budget` refresh the budget meter (`tree_budget` is
    the children's pool — the child ceiling — so the bar fills as children exhaust).
    Ephemeral, never persisted — the durable record is the child run-log."""

    type: Literal["subagent_done"] = "subagent_done"
    tool_call_id: str = ""
    child_id: str
    ok: bool
    stop_reason: str = ""
    summary: str = ""
    tree_spent: int = 0
    tree_budget: int = 0


class DoneEvent(BaseModel):
    type: Literal["done"] = "done"
    stop_reason: str


class VerdictEvent(BaseModel):
    """Reflexion's Loop-1 verdict on a critique-worthy turn (docs/reference/ASSISTANT.md
    "Self-improvement loops"). In the default verify-and-annotate mode it rides
    *after* `DoneEvent` — the answer the user already saw stands, annotated: the
    PWA renders an "unverified claims" note when `passed` is false. The score is
    the aggregated verifier score (0..1) and `issues` are the concrete
    ungrounded-claim / out-of-scope-citation strings the verifiers found. A
    passing turn emits no VerdictEvent at all (nothing to annotate); this event
    appears only when the verifiers flagged something. Ephemeral — never persisted
    (Loop 1 writes nothing).

    `ungrounded_claims` is the structured twin of the grounding subset of `issues`:
    the *verbatim* answer sentences that failed grounding, so the PWA can anchor an
    inline "unverified" flag against the exact prose instead of re-parsing the
    prose `issues` prefix. `issues` stays the full human-readable list (it also
    carries any citation/mutation issues, which have no answer-sentence to anchor).

    `kind` says WHICH check failed, because the PWA's reason and its anchor both depend on
    it: `grounding` claims are answer SENTENCES the owner's notes did not support ("not in
    your notes"), `arithmetic` claims are bare NUMBERS that traced to no tool result,
    argument or owner message. Rendering the second with the first's reason told a jerv
    owner — whose agent reads no notes at all — that a figure was "not in your notes"."""

    type: Literal["verdict"] = "verdict"
    passed: bool
    score: float
    issues: list[str] = Field(default_factory=list)
    ungrounded_claims: list[str] = Field(default_factory=list)
    kind: Literal["grounding", "arithmetic"] = "grounding"


class GeneralKnowledgeEvent(BaseModel):
    """The neutral provenance label for a turn answered purely from the model's own
    world knowledge — zero retrieval (no note sources, no graph entities) yet a
    substantive claim (docs/reference/ASSISTANT.md). Like `VerdictEvent` it rides *after*
    `DoneEvent`, but it is NOT a warning: it carries no claims and is mutually
    exclusive with the amber verdict (a turn that retrieved nothing can't be
    grounding-flagged; a turn that retrieved evidence is judged by the verifiers
    instead). The PWA renders a calm "from general knowledge — not your notes" chip.
    A greeting / acknowledgment (no substantive claim) emits nothing, and nor does a turn
    where a tool read the owner's own records (`ToolOutput.own_data`): a location trail
    surfaces no note, yet its figures are not general knowledge. Ephemeral —
    never persisted (Loop 1 writes nothing)."""

    type: Literal["general_knowledge"] = "general_knowledge"


class LoopStoppedEvent(BaseModel):
    """The router stopped a round that was repeating itself (`llm/repetition.py`), or, with
    `cause` `cut_off`, the output cap cut a round off inside a tool call's arguments. With
    `retrying` the loop runs the round again once, with a note to the model (its stopped
    answer text, if any, has already moved to the thinking trace); without it the turn ends
    (as `repetition` for a second loop, as an error for a second cut). Either way the PWA
    tells the owner."""

    type: Literal["loop_stopped"] = "loop_stopped"
    retrying: bool
    cause: Literal["repetition", "cut_off"] = "repetition"


class HistoryCompactedEvent(BaseModel):
    """This turn's render moved the replay floor (`history_replay.advance_floor`): older
    results went to stubs, so the prompt no longer extends the last one and the engine
    re-reads most of the chat. Sent once, before the first model call, so the PWA can name
    that wait "Compacting a long chat" instead of "Reading your prompt". Ephemeral."""

    type: Literal["history_compacted"] = "history_compacted"


class SessionTitledEvent(BaseModel):
    """The server named this unnamed chat from its first message (agent/chat_title.py), so
    the PWA re-reads its chat list and shows the title before the turn settles. Ephemeral."""

    type: Literal["session_titled"] = "session_titled"
    title: str


ChatEvent = Annotated[
    TextDelta
    | ReasoningDelta
    | ReasoningReclassify
    | ToolCallDelta
    | ToolCallEvent
    | ToolResultEvent
    | ToolViewEvent
    | ToolCallPatchEvent
    | PlanEvent
    | ToolProgressEvent
    | JobEnqueuedEvent
    | UsageEvent
    | SubagentSpawnedEvent
    | SubagentProgressEvent
    | SubagentUsageEvent
    | SubagentDeltaEvent
    | SubagentToolEvent
    | SubagentNoteEvent
    | SubagentDoneEvent
    | OwnerNoteReadEvent
    | DoneEvent
    | VerdictEvent
    | GeneralKnowledgeEvent
    | HistoryCompactedEvent
    | SessionTitledEvent
    | LoopStoppedEvent,
    Field(discriminator="type"),
]
