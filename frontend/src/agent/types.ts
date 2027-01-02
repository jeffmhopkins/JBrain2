// The agent chat wire shapes, mirroring backend agent/contracts.py. These cross
// the SSE wire from /api/chat (ChatEvent) and carry the tool-result views the
// component registry renders (ViewPayload / CitationRef). Hand-written until
// OpenAPI generation lands (docs/reference/DEVELOPMENT.md "TypeScript").

export type Domain = "general" | "health" | "finance" | "location";
export type Surface = "inline" | "sheet" | "dialog";

export interface FactRef {
  kind: "fact";
  fact_id: string;
  label: string;
}
export interface EntityRef {
  kind: "entity";
  entity_id: string;
  label: string;
  domain: Domain;
  /** Other surface forms (aka) — used to linkify a prose name that isn't the
   * canonical label (e.g. "Jeff Hopkins" for an entity canonically "Me"). */
  aliases?: string[];
  /** The entity's current-fact statements as read (read_entity only) — backend uses
   * them to ground a fact-value answer; the UI doesn't render them (the same prose is
   * already in the Worked step). Empty for find_entity/relate and related-object chips. */
  facts?: string[];
  /** Whether this ref MINTED the entity or matched one already on file. The write path
   * has always known it and has always said so to the MODEL ("new entity" / "already
   * known"); it reached the owner nowhere, so the screen could not distinguish "I made a
   * new record for Boss" from "I matched Boss to the one you already have" — which on a
   * note introducing something new is the whole of what he wants to know. */
  created?: boolean;
  /** The entity's own kind — person, thing, animal, place. NOT `kind` above, which is
   * this ref's discriminator and is always the literal "entity". */
  entity_kind?: string;
}
export interface NoteRef {
  kind: "note";
  note_id: string;
  label: string;
}

/** What became of one fact the agent wrote (D3 of AGENT_INGEST_CONVERSATION_PLAN).
 * Reported by the WRITE PATH — `supersession.decide()` owns which of these a write
 * became, never the model — so a step renders what landed, not what was asked for. */
export type WriteStatus = "written" | "replaced" | "held";

/** One graph write a tool made, carried on its result and persisted onto the turn so
 * the step renders identically live and on reopen. `domain` is per fact, not per call:
 * one note's writes can land in different domains and each must NAME its own (D3 —
 * "never color alone"). */
export interface FactWrite {
  fact_id: string;
  /** The whole statement — the fallback when the edge parts below are absent. */
  label: string;
  domain: Domain;
  /** D3's three states, reduced from the write path's seven-word outcome vocabulary
   * SERVER-SIDE (`contracts.write_status`), so one table decides it rather than each
   * renderer. Optional on the wire only because an older persisted turn predates it —
   * `writeVerb`/`tallyWrites` fall back to `outcome`, never to "written". */
  status?: WriteStatus;
  /** The precise word the write path used — `already`, `closed`, `historical`,
   * `promoted` and the three above. Carried because `status` is a lossy reduction and
   * this is what the ledger and a debug read want. */
  outcome?: string;
  /** The graph edge, so a write renders in the shipped `predicate → value` form the
   * entity page and the review inbox already use rather than a second one. */
  predicate?: string;
  qualifier?: string | null;
  value?: string;
  /** The statement this write superseded — the "current" half of the shipped
   * before→after diff. Only ever set with `status: "replaced"`. */
  replaced?: string;
  /** D12: committed from an attachment (a photo, an OCR'd page) rather than the note's
   * own prose. Marked by the write path, never inferred from the tool name. */
  from_attachment?: boolean;
  /** Why the write path held back, or what it noticed going ahead.
   * `"attribute_collision"` is the one that matters on screen: the value on file
   * DISAGREED, and this one is live because it is NEWER — not because anything decided
   * between them. It has only ever existed inside the free-text result the MODEL reads,
   * so a contradicted supersession has rendered identically to a clean one, and a
   * conversation write files no review card to catch it either. */
  hold_reason?: string;
}
export type CitationRef = FactRef | EntityRef | NoteRef;

/** A tool result's rich UI: a registered component name + data-only slots. Never
 * model-authored markup — an unknown `view` renders nothing (DESIGN.md). */
export interface ViewPayload {
  view: string;
  surface: Surface;
  data: Record<string, unknown>;
  refs: CitationRef[];
  /** The originating tool call, stamped onto the view by the live reducer and on reopen.
   * It places the card where its call ran in the prose (`answerRuns`), and lets a
   * re-emitted view (the subagent_synthesis roster the fan re-sends as each child settles)
   * replace the last one rather than stack. */
  tool_call_id?: string;
}

// --- Streaming chat events (the /chat SSE union, discriminated on `type`) ---

export interface TextDelta {
  type: "text_delta";
  text: string;
}
/** A slice of the model's streamed reasoning trace (gpt-oss/GLM). Renders into the
 * collapsible "thinking" disclosure; never part of the answer. */
export interface ReasoningDelta {
  type: "reasoning_delta";
  text: string;
}
/** Move the answer's most-recently-streamed tail into the thinking trace. The local
 * gpt-oss harmony route streams a tool-call round's leaked analysis live into the answer
 * before the tool call is known; once it's known, the loop emits this so the tail hops
 * from the answer bubble into the "thinking" disclosure (`text` is the exact run to move).
 * Keeps the answer streaming live on the local route while leaked analysis still ends up
 * as thinking. The final, non-tool round's content is the real answer and is never moved. */
export interface ReasoningReclassify {
  type: "reasoning_reclassify";
  text: string;
}
/** A slice of the arguments of the tool call the model is writing now (raw JSON text), so a
 * long one shows as it grows instead of the turn going quiet. `chars` is the call's length so
 * far. Ephemeral: the whole call lands as `tool_call` once written. */
export interface ToolCallDelta {
  type: "tool_call_delta";
  index: number;
  name: string;
  text: string;
  chars: number;
}
/** The router stopped a round that was repeating itself, or (`cause` "cut_off") the output
 * cap cut a round off inside a tool call's arguments. `retrying`: the loop runs it again once
 * with a note to the model; otherwise the turn ends on it. */
export interface LoopStoppedEvent {
  type: "loop_stopped";
  retrying: boolean;
  cause?: "repetition" | "cut_off";
}
export interface ToolCallEvent {
  type: "tool_call";
  id: string;
  name: string;
  arguments: Record<string, unknown>;
}
/** A note a read tool surfaced this turn, for the response's source cards. */
export interface NoteSource {
  note_id: string;
  domain: string;
  snippet: string;
}
/** A web page a jerv internet tool reached this turn — the real URL it surfaced
 * (a search hit / the fetched page), rendered as a tappable favicon citation chip.
 * The favicon is served on-box from `/api/agent/favicon` (the client never touches
 * the third-party host). */
export interface WebSource {
  url: string;
  title: string;
  /** Whether a tool opened and read the page (`web_fetch` and the like). False for a page
   * that only came back as a search result; absent on rows stored before the flag. */
  read?: boolean;
}
/** A Proposal a tool staged this turn — surfaced as a "Review proposal" chip. */
export interface ProposalRef {
  proposal_id: string;
  kind: string;
}
export interface ToolResultEvent {
  type: "tool_result";
  tool_call_id: string;
  ok: boolean;
  summary: string;
  sources?: NoteSource[];
  web_sources?: WebSource[];
  proposal?: ProposalRef | null;
  entities?: EntityRef[];
  /** Graph writes this call made (D3). Absent for every tool that writes nothing —
   * an empty array from a write tool means "it wrote nothing", which is a different
   * statement and renders differently. */
  facts?: FactWrite[];
  /** The call asserted only a PREFIX of what it was given — a batch cut short by the
   * step/tool-error caps (`loop.py`), or arguments the ledger capped. Constraint 6
   * turns on this distinction, so the step says it out loud rather than showing a
   * short list as if it were the whole one. */
  truncated?: boolean;
  /** The handler's one-line ANSWER for the Worked row's right-hand side. Absent for a tool
   * whose result is already carried structurally; never a restatement of `summary`. */
  result_brief?: string;
  /** The arguments the TOOL recorded, where they differ from the ones the model sent —
   * they REPLACE the step's `args`. Only `ask_owner` sends them, and only because it mints
   * its question ids server-side: the step this client builds its question block from is
   * otherwise the model's raw arguments, which carry no ids at all. Absent for every other
   * tool, whose step keeps what the model sent. */
  args?: Record<string, unknown> | null;
}
export interface ToolViewEvent {
  type: "tool_view";
  tool_call_id: string;
  view: ViewPayload;
}
/** A running tool call's label changed in place (a Coder session's ACP
 * `tool_call_update` with a new title, kind or input). `name` / `arguments` are null when
 * that part did not change. Coder only; the Coder screen (C4) renders it. */
export interface ToolCallPatchEvent {
  type: "tool_call_patch";
  id: string;
  name: string | null;
  arguments: Record<string, unknown> | null;
}
/** One entry of a Coder session's plan (ACP `plan`). */
export interface PlanEntry {
  content: string;
  status: "pending" | "in_progress" | "completed";
  priority: "high" | "medium" | "low";
}
/** A Coder session's whole current plan, replacing the last one. */
export interface PlanEvent {
  type: "plan";
  entries: PlanEntry[];
}
/** A progress tick a still-running tool emitted (image generation): the sampler
 * step + total and an optional sharpening preview (a base-64 data URI the backend
 * authored). Ephemeral — drives the live in-chat preview, never persisted. */
export interface ToolProgressEvent {
  type: "tool_progress";
  tool_call_id: string;
  step: number;
  total: number;
  preview?: string | null;
  /** A human phase for a multi-step tool ("Analyzing frame 12/30"); image gen omits it. */
  label?: string | null;
  /** The run's own ordered stage names, so the progress UI draws the engine's real phases
   * instead of a hardcoded list (deep_research's `briefing` engine sends Gather/Read/Write);
   * absent keeps the frontend's canonical fallback list. */
  phases?: string[] | null;
  /** What a writer added to its draft and its thinking since the last frame (the briefing
   * writer), appended in order like a chat turn's deltas; `restart` clears both first (a repair
   * pass writing again). Display-only, ephemeral, never the answer. */
  preview_delta?: string | null;
  reasoning_delta?: string | null;
  restart?: boolean;
}
/** One still of a rendering video's filmstrip, `t` seconds into the video. */
export interface StripStill {
  t: number;
  src: string;
}
export interface JobEnqueuedEvent {
  type: "job_enqueued";
  job_id: string;
  summary: string;
}
/** Live context-window accounting — rides after each model turn (every ReAct step)
 * so the composer can show a "context used" meter. `input_tokens` is the prompt the
 * model just consumed (the fullest the context has been this turn); `context_window`
 * is the resolved model's total window (a local model's gateway `-c`). `slot` names the
 * engine slot the turn ran in ("interactive" for the chat, "scheduled" for a plan step), so
 * the meter's expanded list files the fill under it. Display only. */
export interface UsageEvent {
  type: "usage";
  input_tokens: number;
  output_tokens: number;
  context_window: number;
  slot?: string;
}
export interface DoneEvent {
  type: "done";
  stop_reason: string;
}
/** The server's run id for the in-flight turn, surfaced by `api.chat` as a synthetic
 * first event (read from the X-Run-Id header) so the composer's Stop can cancel the
 * turn server-side — the turn now runs detached from the SSE connection, so closing
 * the stream no longer stops it. Captured by the hook; never rendered, never persisted. */
export interface RunEvent {
  type: "run";
  run_id: string;
}
/** Reflexion's Loop-1 verdict on a critique-worthy turn — rides *after* `done`,
 * only when the verifiers flagged something (a passing turn emits none). The PWA
 * renders an "unverified claims" flag when `passed` is false; `ungrounded_claims`
 * are the verbatim answer sentences to anchor each flag against (the structured
 * twin of the grounding `issues`). Ephemeral — never persisted. */
export interface VerdictEvent {
  type: "verdict";
  passed: boolean;
  score: number;
  issues?: string[];
  ungrounded_claims?: string[];
  /** Which check failed: `grounding` claims are answer SENTENCES the owner's notes did not
   * support; `arithmetic` claims are bare NUMBERS that traced to no tool result. Absent
   * from an older server, which sent BOTH kinds untagged — `verdictKind` infers it. */
  kind?: "grounding" | "arithmetic";
}
/** Neutral provenance label — rides *after* `done` when a turn was answered purely
 * from the model's own world knowledge (zero retrieval) with a substantive claim.
 * NOT a warning: it carries no claims and never co-occurs with `verdict` (a turn
 * that retrieved nothing can't be grounding-flagged). The PWA renders a calm "from
 * general knowledge — not your notes" chip. Ephemeral — never persisted. */
export interface GeneralKnowledgeEvent {
  type: "general_knowledge";
}
/** This turn's render moved jerv's replay floor: older tool results went to stubs, so the
 * engine re-reads most of the chat before the first token. Sent once, before the first model
 * call; the status line names that wait "Compacting a long chat". Ephemeral. */
export interface HistoryCompactedEvent {
  type: "history_compacted";
}
/** The server named this unnamed chat from its first message (agent/chat_title.py), beside
 * the turn. The PWA re-reads its chat list so the title shows before the turn settles. */
export interface SessionTitledEvent {
  type: "session_titled";
  title: string;
}
/** A web-sandboxed sub-agent child `jerv` launched inside a `spawn_subagent` fan
 * (docs/archive/SUBAGENT_SPAWNING_PLAN.md). `tool_call_id` anchors the row under the spawning
 * tool call; `child_id` keys it; `persona` is a neutral text tag (never a color).
 * Backend-authored live telemetry — ephemeral, never persisted. */
export interface SubagentSpawnedEvent {
  type: "subagent_spawned";
  tool_call_id: string;
  child_id: string;
  persona: string;
  label: string;
  depth: number;
  /** Which wave of a staged (feeding) fan this child is in (0-based; 0 for a flat fan). */
  wave?: number;
  /** For a wave-2 consumer, the earlier-wave producer labels fed into it ("← fed by …"). */
  fed_from?: string[];
}
/** A status tick for a running child. `phase` is a coarse working word (children run
 * non-streaming in v1). `tree_spent`/`tree_budget` snapshot the shared tree pool for
 * the budget meter. Ephemeral. */
export interface SubagentProgressEvent {
  type: "subagent_progress";
  tool_call_id: string;
  child_id: string;
  phase: string;
  /** The child's ReAct step so far (0 at launch) — drives the live "· N steps" count. */
  step: number;
  tree_spent: number;
  tree_budget: number;
  /** What a builder's running tool reports of itself ("Queued 2nd for a render"); empty
   * between tools. Absent from an older box. */
  activity?: string;
}
/** A running child's live context fill (its loop's per-call usage, forwarded by
 * child_id) so the fan row shows a context meter — the non-streaming twin of the
 * parent turn's UsageEvent. `used` is the latest call's prompt+output; `context_window`
 * is the child model's total window. Ephemeral. */
export interface SubagentUsageEvent {
  type: "subagent_usage";
  tool_call_id: string;
  child_id: string;
  used: number;
  context_window: number;
}
/** A live token slice from a running child: its loop streams turns, and each
 * answer/reasoning chunk is forwarded (tagged by child_id) so the fan shows the child
 * working — a live mini-transcript. Ephemeral. */
export interface SubagentDeltaEvent {
  type: "subagent_delta";
  tool_call_id: string;
  child_id: string;
  channel: "answer" | "reasoning";
  text: string;
}
/** A tool step a running child took — forwarded so the fan's child frame shows its
 * work as a live "Worked" list (`arg` is the query/url it used). Ephemeral. */
export interface SubagentToolEvent {
  type: "subagent_tool";
  tool_call_id: string;
  child_id: string;
  name: string;
  arg: string;
  ok: boolean;
  /** The card the step made (a builder's page or document), shown in its chat as it is
   * made. Live only: the stored turn keeps the step without it. */
  view?: ViewPayload | null;
}
/** A child finished: `ok` (clean substantive answer) → green ✓, else → rose ✕.
 * `summary` is its answer or error/truncation note (shown on expand); the budget
 * snapshot refreshes the meter. Ephemeral. */
export interface SubagentDoneEvent {
  type: "subagent_done";
  tool_call_id: string;
  child_id: string;
  ok: boolean;
  stop_reason: string;
  summary: string;
  tree_spent: number;
  tree_budget: number;
}

/** Crew talk around a helper running beside jerv: jerv's direction to it ("message"), or
 * its own question, finding, or word to another helper. The helper's own three also arrive
 * as its `subagent_tool` steps, so only jerv's direction adds to what a lane shows.
 * Ephemeral. */
export interface SubagentNoteEvent {
  type: "subagent_note";
  tool_call_id: string;
  child_id: string;
  kind: "question" | "progress" | "told" | "message";
  text: string;
  to: string;
}

/** One message the owner sent jerv mid-turn, as the turn recorded it. Times are unix seconds. */
export interface OwnerNote {
  id: string;
  text: string;
  sent_at: number;
  read_at: number;
  /** Set when another chat sent it instead (a message, or the reply to one): drawn as that
   * chat's bubble, never the owner's. */
  relay?: RelayNote | null;
  /** The files the owner attached to it, drawn as chips on its bubble. */
  files?: ChatAttachment[] | null;
}

/** What came in from another chat mid-reply, read at a tool step. */
export interface RelayNote {
  kind: "message" | "reply";
  id: string;
  from: { id: string; title: string };
  sent_by: "card" | "grant" | null;
}

/** jerv read what the owner sent mid-turn: it rode in on the result of `tool_call_id`. */
export interface OwnerNoteReadEvent {
  type: "owner_note_read";
  tool_call_id: string;
  notes: OwnerNote[];
}

export type ChatEvent =
  | TextDelta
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
  | DoneEvent
  | RunEvent
  | VerdictEvent
  | GeneralKnowledgeEvent
  | HistoryCompactedEvent
  | SessionTitledEvent
  | LoopStoppedEvent
  | SubagentSpawnedEvent
  | SubagentProgressEvent
  | SubagentUsageEvent
  | SubagentDeltaEvent
  | SubagentToolEvent
  | SubagentDoneEvent
  | SubagentNoteEvent
  | OwnerNoteReadEvent;

/** A persisted conversation turn (GET /api/sessions/{id}/transcript) — replays a
 * session on reopen. Assistant turns carry their tool steps + note sources. */
/** One Coder subagent as its `task` step stores it (`transcript_accumulator._subagent`). */
export interface StoredSubagentChild {
  child_id: string;
  persona: string;
  label: string;
  depth: number;
  status: "running" | "done" | "failed";
  step?: number;
  trace?: (
    | { kind: "reasoning"; text: string }
    | { kind: "tool"; name: string; arg: string; ok: boolean }
  )[];
  summary?: string;
  /** The answer so far, while the child still works (a live turn's snapshot). */
  answer?: string;
}

export interface TranscriptTurn {
  role: "user" | "assistant";
  content: string;
  tools: {
    id: string;
    name: string;
    ok: boolean | null;
    /** The call's arguments, persisted so an expanded step replays what it ran. */
    args?: Record<string, unknown>;
    /** The verbatim result text, persisted so a step's result rung replays on
     * reopen — the only content a sourceless tool (the web tools) can show. */
    summary?: string;
    /** A running tool's progress so far, only in a live turn's snapshot (never stored). */
    progress?: {
      step: number;
      total: number;
      preview?: string;
      label?: string;
      phases?: string[];
      reasoning?: string;
    };
    sources: NoteSource[];
    /** Web pages a jerv internet tool reached (favicon citation chips), persisted
     * so the chips and their [^n] targets replay on reopen. */
    web_sources?: WebSource[];
    /** A staged proposal / resolved entities the step surfaced, persisted so the
     * bubble's chips and inline links replay on reopen (not just note sources). */
    proposal?: ProposalRef | null;
    entities?: EntityRef[];
    /** The graph writes the call made and whether it was cut short (D3), persisted so
     * a conversation reopened days later renders the same writes it did live — the
     * turn, not the tool-call ledger, is what survives the event stream. */
    facts?: FactWrite[];
    truncated?: boolean;
    /** The handler's one-line answer for the Worked row, persisted so a reopened turn's
     * strip still says what came back. A ledger that exists only live is a ledger you
     * cannot go back and check. */
    result_brief?: string;
    /** A rich tool-result view (e.g. a list_card), persisted so it replays too. */
    view?: ViewPayload | null;
    /** A Coder edit's `diff` views, one per file it changed (a later one for a path
     * replacing the earlier), as the live reducer builds them. */
    diffs?: ViewPayload[];
    /** A Coder `task` call's subagents, kept on the step: their work lives nowhere else
     * once the turn ends (a jerv child is a session of its own instead). */
    fan?: { children?: StoredSubagentChild[] };
    /** The answer-text length when the tool was called — the split point an image
     * turn replays around (preamble → image → reply). */
    text_offset?: number;
    /** The reasoning-trace length when the tool was called — where it interleaves into
     * the "Thinking" disclosure on reopen (like a sub-agent's trace). */
    reasoning_offset?: number;
    /** What the owner sent mid-turn that jerv read on this step's result. */
    owner_notes?: OwnerNote[];
  }[];
  /** The assistant turn's reasoning trace (gpt-oss/GLM), for the "thinking"
   * disclosure; "" for user turns and non-reasoning models. */
  reasoning?: string;
  /** Files the owner attached to a user turn, replayed as chips inside the
   * bubble. Present (and possibly empty) on user turns; absent on assistant ones. */
  attachments?: ChatAttachment[];
  /** An assistant turn's total wall time in ms (run start → recorded at settle), for the
   * bubble's "Thought for …" label on reopen. Null/absent for user turns, turns with no run,
   * and a live snapshot. */
  elapsed_ms?: number | null;
  /** A Coder turn's latest plan, from the live-run snapshot
   * (`TranscriptAccumulator.render_snapshot`) or the stored turn. Null for other turns. */
  plan?: PlanEntry[] | null;
  /** Why an assistant turn's run ended ("end_turn", "repetition", "budget", …), so a reopened
   * failed turn still shows its failure. Null/absent for user turns and run-less turns. */
  stop_reason?: string | null;
  /** A plan auto-continuation turn's place in its plan, or the reminder that started a reminder
   * turn, drawn as the divider above it. Null/absent for every turn the owner started. */
  continuation?: TurnMarker | null;
  /** The turn's place in the chat: what a quote of it names it by. */
  seq?: number;
  /** When the turn was written (ISO 8601), for a quote's reference line. */
  at?: string | null;
  /** An owner turn's message-menu marks: what it quoted or corrected, and whether it replaced
   * an edited message. Null/absent on every other turn. */
  meta?: TurnMeta | null;
}

/** One earlier message an owner turn points back at, by the message menu's Quote or Edit. */
export interface MessageRef {
  /** `quote` names a message; `fix` is an older message of the owner's this one corrects. */
  kind: "quote" | "fix";
  role: "user" | "assistant";
  /** The quoted turn's place in the chat; null when it could not be found. */
  seq: number | null;
  at: string | null;
  excerpt: string;
}

export interface TurnMeta {
  refs?: MessageRef[];
  edited?: boolean;
}

/** A quote or correction as it rides a send: the message's words, and its seq when known. */
export interface ChatRefIn {
  kind: "quote" | "fix";
  role: "user" | "assistant";
  text: string;
  seq?: number;
}

/** Which step an auto-continued plan turn set out to do, of how many the plan has. */
export interface PlanContinuation {
  step: number;
  of: number;
}

/** The reminder whose going off started this turn, and when it was due. */
export interface ReminderWentOff {
  reminder: string;
  fire_at: string;
}

/** The owner moved or stopped one of the chat's reminders by hand, and jerv's turn after it
 * was told (owner 2026-12-23). `fire_at` is the new time, or a stopped one's old time; `left`
 * counts the occurrences a stop ended; `changes`, how many this one turn covers. */
export interface ReminderChanged {
  reminder_change: "moved" | "stopped";
  reminder: string;
  fire_at: string;
  left: number;
  changes?: number;
}

/** The future task (or two of a chat's, merged) whose due time started this turn
 * (docs/plans/FUTURE_TASKS_PLAN.md §8): its title, and when it was booked for. */
export interface FutureTaskRan {
  future_task: string;
  fire_at: string;
}

/** The message from another of the owner's chats that started this turn
 * (docs/archive/CROSS_CHAT_MESSAGES_PLAN.md). `sent_by` says how he let it go: read on its card,
 * or under his standing OK for that chat, unread. */
export interface RelayCameIn {
  relay: {
    id: string;
    from: { id: string; title: string };
    words: string;
    sent_by: "card" | "grant" | null;
    /** When the owner's answer to its question started this turn (X4). */
    answered?: { question: string; answer: string; passed?: boolean };
  };
}

/** A question the chat reading this one's message asked the owner: shown here, where he
 * answers it (X4). */
export interface RelayQuestionCameIn {
  relay_question: {
    id: string;
    question_id: string;
    from: { id: string; title: string };
    question: string;
    options: string[];
  };
}

/** A new version of this chat's document, which another chat it lent it to (Can edit) wrote
 * (X5b). */
export interface RelayEditCameIn {
  relay_edit: {
    edit_id: string;
    from: { id: string; title: string };
    title: string;
    note: string;
  };
}

/** The reply to a message this chat sent another, which started this turn. */
export interface RelayReplyCameIn {
  relay_reply: {
    id: string;
    from: { id: string; title: string };
    words: string;
    reply: string;
  };
}

/** What started a turn the owner did not: a plan step, a reminder, a message from another
 *  chat, or another chat's reply. Drawn above it. */
/** The first thing said in a talk on the watch, and when that talk began (owner 2026-12-24: a
 * line between the talks of the day's Watch chat). */
export interface WatchTalkBegan {
  talk_began: string;
}

/** The widget watch whose alert woke this turn (WIDGETS_PLAN.md §6): the widget, the line the
 * phone got, and when. */
export interface WatchWoke {
  watch_woke: string;
  line: string;
  at: string;
}

export type TurnMarker =
  | WatchTalkBegan
  | WatchWoke
  | PlanContinuation
  | ReminderChanged
  | ReminderWentOff
  | FutureTaskRan
  | RelayCameIn
  | RelayReplyCameIn
  | RelayQuestionCameIn
  | RelayEditCameIn;

export type ChatRelayAnswer = "once" | "chat" | "no";
export type ChatRelayState =
  | "waiting"
  | "replaced"
  | "declined"
  | "sent"
  | "taken_back"
  | "read"
  | "done"
  | "failed";

/** A message one chat sent another, as the server holds it (GET /api/chat-relays/{id}). */
export interface ChatRelay {
  id: string;
  from_chat: { id: string; title: string };
  to: { id: string; title: string };
  words: string;
  answer: ChatRelayAnswer | null;
  sent_by: "card" | "grant" | null;
  state: ChatRelayState;
  /** What the other chat answered, once its turn ended, and where its way back stands. */
  reply?: string | null;
  reply_state?: "due" | "read" | "done" | "failed" | null;
  /** The other chat's tool steps on it so far. */
  steps?: { name: string; ok: boolean }[];
  asked_at?: string | null;
  /** What it links, going out with it and coming back with its reply. */
  items?: ChatRelayItem[];
  /** What the chat reading it asked the owner about it, oldest first (X4). */
  questions?: ChatRelayQuestion[];
}

export interface ChatRelayQuestion {
  id: string;
  question: string;
  options: string[];
  state: "waiting" | "answered" | "delivered" | "failed";
  answer: string | null;
  /** He let it go on without his answer. */
  passed: boolean;
}

/** A thing a message links: it stays on the shelf of the chat that made it. */
export interface ChatRelayItem {
  id?: string;
  key: string;
  title: string;
  kind: "image" | "audio" | "video" | "document" | "report" | "file";
  direction?: "out" | "back";
  mode: "read" | "edit";
  why: string;
  unlinked?: boolean;
}

/** A thing another chat lent this one, for its shelf (GET /api/chat-relays/linked). */
export interface LinkedItem {
  item: ChatRelayItem & { id: string };
  maker: { id: string; title: string };
  /** False once the two chats can't talk: shown as no longer available. */
  live: boolean;
}

/** A session's still-running detached turn, looked up after a full PWA reload
 * (GET /api/chat/sessions/{id}/live-run) so the controller can reattach to it. */
export interface LiveRun {
  /** The live turn's run id, to reconnect its SSE stream (GET /chat/runs/{id}/stream). */
  runId: string;
  /** The turn's render SO FAR (answer / tool steps / reasoning) in the stored-turn shape,
   * so the reattach seeds its bubble from this — the deep-research card and partial answer
   * show immediately, independent of the live frame buffer (whose early frames a long fan
   * has already evicted). Null when the server holds no snapshot yet (task just started). */
  snapshot: TranscriptTurn | null;
  /** The absolute frame offset the snapshot reaches — the reattach resumes the live stream
   * at this index, so it neither replays a frame already in the snapshot nor misses one. */
  frameIndex: number;
  /** How long the turn has run so far (ms, server-measured), so a reattached bubble's
   * total-time label counts from the owner's send rather than from the reload. */
  elapsedMs: number;
  /** What the owner said to begin the turn. The stored transcript holds it only once the turn
   * ends, so an attach mid-turn shows his bubble from this; absent or "" for a turn he did
   * not type (a plan step). */
  question?: string;
  /** The files he sent with those words, bound to his message only once the turn ends too. */
  questionAttachments?: ChatAttachment[];
  /** Set when the live turn is a plan step or a reminder's turn: the divider above its bubble. */
  continuation?: TurnMarker;
  /** What the owner sent mid-turn that jerv has not read yet, shown as waiting bubbles. */
  waitingNotes?: { id: string; text: string; sentAt: number }[];
  /** The turn takes mid-turn messages (a plan step or a reminder's turn does not). */
  takesNotes?: boolean;
  /** The turn's context meter so far. The stream resumes past the frames that set it, so
   * without this an attached chat's meter read 0 until the next step ended. */
  usage?: LiveMeter;
}

/** The live-run snapshot's meter: the last usage event's fill, the turn's carried floor, and
 * each slot the turn filled. */
export interface LiveMeter {
  used: number;
  base: number;
  window: number;
  slot?: string;
  slots: Record<string, { used: number; window: number }>;
}

/** A turn starting or ending anywhere on the box (GET /api/chat/events): how an open chat
 * learns of a run it did not start — the desk panel's spoken turn, a plan step. */
export interface RunAnnouncement {
  type: "run_started" | "run_ended";
  session_id: string;
  run_id: string;
}

// --- Agent sessions (the capability record; /api/sessions) ---

export interface AgentSession {
  id: string;
  title: string;
  status: string;
  /** The selected agent persona (curator | teacher | jerv); defaults to curator. */
  agent: string;
  domain_scopes: string[];
  subject_ids: string[];
  created_at: string;
  last_active_at: string;
  /** Chats-card metadata (server fills these on the list; absent elsewhere). */
  turn_count?: number;
  preview?: string;
  staged_count?: number;
  /** Sub-agent nesting (docs/archive/SUBAGENT_SPAWNING_PLAN.md Wave S4): a child carries its
   * parent's id (nested under it, excluded from top-level bucketing); a parent carries
   * how many direct children it spawned (the rail count). */
  parent_session_id?: string | null;
  subagent_count?: number;
  /** The latest run's status (running | done | error) — the nested rail shows a
   * child's settled outcome (error → rose ✕) and the parent's failed roll-up. */
  last_run_status?: string | null;
  /** jerv's plan state for this conversation (not_approved | approved | in_work),
   * or null when there is no plan — drives the composer-foot plan pill
   * (docs/archive/JERV_PLANNING_TOOL_PLAN.md). */
  plan_status?: string | null;
  /** Who started the chat (pwa | panel | watch | task | camera_alert | tool_review | debug):
   * the Chats row pills the ones the box began rather than the owner. */
  origin?: string | null;
  /** Started from the phone's power-button sheet: the Chats row's "assistant" pill. */
  from_assistant?: boolean;
  /** A live public share link points at this chat — the Chats row shows a link glyph. */
  shared?: boolean;
  /** Whether later chats may search this one, and whether they ever could: the switch and the
   * barred mark show only where `search_eligible` (docs/archive/CHAT_SEARCH_PLAN.md). */
  searchable?: boolean;
  search_eligible?: boolean;
  /** Whether jerv may ask here to search past chats, and whether an Allow for rest of
   * conversation is on. */
  can_search_chats?: boolean;
  past_chats_allowed?: boolean;
  /** A chat jerv could ask in at all, and whether the owner said Never here: the Settings tab
   * shows the Never choice wherever jerv could ask, so a Never can be lifted. */
  could_search_chats?: boolean;
  past_chats_never?: boolean;
  /** Health statistics (food, weight, sleep, heart rate) on in this chat; off, Jerv asks first
   *  with a card (FOOD_TRACKER_PLAN.md "Health statistics per chat"). */
  health_stats?: boolean;
  /** The food log alone readable with health statistics off; on by default. Health statistics
   *  on covers it either way. */
  food_log?: boolean;
  /** Jerv may read the owner's own location history in this chat; off, it asks first with a
   *  card (agent/location_pass.py). */
  location_access?: boolean;
  /** Read answers aloud in this chat (migration 0441); absent from an older box reads on. */
  read_aloud?: boolean;
  /** Starred by the owner (migration 0448): the Chats list's Favorites tab. */
  favorite?: boolean;
  /** Kept this many days after the last message, then archived or deleted; null is forever
   * (docs/archive/CHAT_PANEL_TABS_PLAN.md W2). */
  retention_days?: number | null;
  retention_action?: RetentionAction;
  /** When the sweep next acts on it (the later of the last message and when the limit was set
   * or the chat unarchived, plus the days); null while kept forever. */
  retention_due_at?: string | null;
  /** Reminders still to run in this chat and the soonest one's time (list view only): the
   *  Chats row's and the top bar's timer chip. */
  reminder_count?: number;
  next_reminder_at?: string | null;
  /** The chat's open watches as its Chats row's pill shows them (list view only); null with
   *  none, so the pill goes when the last watch ends (api/widgets.py WatchPill). */
  watch_pill?: WatchPill | null;
  /** Whether jerv may schedule work here, and whether its future tasks show on the Tasks page
   * (the Settings tab's Future tasks section, FUTURE_TASKS_PLAN §6). */
  future_tasks_policy?: FutureTasksPolicy;
  future_tasks_listed?: boolean;
  /** The last completed turn's context fill + the window it ran against, so the
   * composer's context-usage meter restores when this chat is reopened (null/absent
   * until a turn reports usage). */
  context_tokens?: number | null;
  context_window?: number | null;
  /** Each engine slot the chat engaged → its latest fill: the meter's tap-to-expand list. */
  context_slots?: Record<string, { used: number; window: number }>;
}

export interface SessionCreate {
  domain_scopes: string[];
  subject_ids?: string[];
  title?: string;
  /** The selected agent persona; omitted defaults to curator on the server. */
  agent?: string;
  /** Whether later chats may search this one; omitted is yes. */
  searchable?: boolean;
  /** Started from the phone's power-button sheet. */
  from_assistant?: boolean;
}

export type PastChatAnswer = "once" | "chat" | "no";

/** One time jerv asked to search past chats, and where it stands. */
export interface PastChatAsk {
  id: string;
  session_id: string;
  words: string;
  answer: PastChatAnswer | null;
  state:
    | "waiting"
    | "replaced"
    | "ready"
    | "lapsed"
    | "running"
    | "done"
    | "unfinished"
    | "stopped";
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

/** A file the owner attached to a chat turn (POST /api/sessions/{id}/attachments).
 * Rendered as a compact chip in the composer and inside the user bubble. */
export interface ChatAttachment {
  id: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  /** Added on the Artifacts shelf without being sent: jerv was told its name only. */
  shelved?: boolean;
  /** A run's read-only copy of one of its task's attachments, brought from the task. */
  from_task?: boolean;
}

/** A calendar → Full Brain handoff's appointment: the title the owner sees on
 * the composer pill, the id the agent resolves (read_appointment). */
export interface AppointmentRef {
  id: string;
  title: string;
}

/** One answer to a note thread's open question, carried by the send that answers it.
 * `question_id` is the id `ask_owner` recorded with the question — a joined prose string
 * could not say which answer answers which, and a mispaired answer becomes a wrong
 * sentence in the owner's own note. */
export interface ChatAnswer {
  question_id: string;
  answer: string;
}

export interface ChatRequest {
  session_id: string;
  message: string;
  history?: ChatMessage[];
  /** The message menu's quotes and correction, by reference. */
  refs?: ChatRefIn[];
  /** Edit and rerun: the owner's latest message as shown; that exchange comes off the chat. */
  edit_of?: string;
  /** An appointment the owner is asking about (a calendar handoff). The id lets
   * the agent resolve the exact appointment; it never enters the transcript. */
  appointment_id?: string;
  /** The PWA's live position for this turn — the same warm geolocation fix note
   * sends attach (only when capture is on). Lets the location tool answer from the
   * phone's current spot; turn-local, never persisted. */
  latitude?: number;
  longitude?: number;
  /** Ids of files the owner attached this turn (uploaded ahead of the send). The
   * agent reads their extracts/vision; the bubble shows them as chips. */
  attachment_ids?: string[];
  /** The owner's per-conversation agent-model pick (the chat panel's Settings tab):
   * a LOCAL catalog id the turn's agent.turn runs on instead of the resolved default.
   * Turn-local — never persisted on the session; the backend validates it against the
   * catalog and ignores an unknown id (the turn runs on the default). */
  model?: string;
  /** The pick's reasoning level: how hard this turn's model thinks, overriding the
   * task's stored effort. Same tolerance as `model` — the backend drops an unknown
   * value and never sends it to a non-reasoning model. (Inline union rather than
   * client.ts's ReasoningEffort: client.ts imports this module.) */
  reasoning_effort?: "none" | "low" | "medium" | "high";
  /** The owner's answers to a note thread's open question set, riding the same send as
   * whatever free text is in the composer — one send is one turn (§3b I7). Turn-local
   * like `appointment_id`; the transcript records `message` verbatim. */
  answers?: ChatAnswer[];
  /** This turn carries a Proposal ENACT OUTCOME the owner just produced inline (not
   * owner prose): `message` is the server-authored summary, framed as a data report so
   * the assistant acknowledges and continues without re-staging declined items. */
  proposal_outcome?: boolean;
  /** This turn carries the RESULT of a deferred tool call that just finished off-turn
   * (a full analyze_stream analysis): `message` is the server-authored summary + transcript,
   * framed as a data report so jerv acknowledges the finished work and can quote it. */
  deferred_outcome?: boolean;
  /** A widget card's Ask Dave message (WIDGETS_PLAN.md §5b): Dave's words, confirmed by the
   * owner word for word, posted as his message; the turn starts as having read outside text. */
  widget_ask?: boolean;
  /** The widget whose Ask Dave this is; the box checks the message against it. */
  widget_id?: string;
  /** This turn is the reply the owner's answer to a past-chats ask starts. The server writes what
   * jerv is told from the stored answer; `message` is ignored. */
  chat_search_ask?: string;
  /** The owner pressed Compact now: this turn trims the chat to its keep level first. */
  compact?: boolean;
  /** A Coder chat's Plan/Build toggle: OpenCode's no-edit plan agent, or its build agent.
   * Coder chats only; every other chat ignores it. */
  coder_mode?: CoderMode;
}

/** The OpenCode agent a Coder turn runs as (its ACP session mode). */
export type CoderMode = "build" | "plan";

// --- Proposals (the review inbox; /api/proposals) ---

export type ProposalKind =
  | "correction"
  | "knowledge"
  | "merge"
  | "appointment"
  | "wiki-restructure"
  | "egress"
  // Guided intake (W6): an editable mint-a-link draft, and a captured submission
  // materialized into a single note for review.
  | "intake-link"
  | "intake-submission"
  // Something Jerv wants to type or press on the owner's PC (JControl).
  | "jcontrol"
  // A picture Jerv wants to cast to one of the house's TVs.
  | "cast"
  // A chat asking to talk and listen through one of the cameras, for a set time.
  | "camera-talk"
  // One-leaf removals jerv stages, a Minecraft server change, and a change to the
  // owner's standing instructions (prefs_write).
  | "remove-library-video"
  | "remove-research-report"
  | "minecraft"
  | "owner-prefs";

export interface ProposalNode {
  id: string;
  parent_id: string | null;
  type: "group" | "leaf";
  op: string;
  label: string;
  preview: Record<string, unknown>;
  deps: string[];
  status: string;
}

export interface ProposalDetail {
  id: string;
  kind: ProposalKind;
  status: string;
  domain: string;
  title: string;
  nodes: ProposalNode[];
}

export type Decision = "approve" | "reject";

export interface EnactResult {
  enacted: string[];
  held: string[];
  /** Approved leaves that were tried and refused at enact (a TV that turned a cast away),
   * each with why. Absent from an older box. */
  failed?: { id: string; label: string; reason: string }[];
  /** A server-authored, DB-derived summary of what the enact did (approved /
   * corrected / declined-with-reason / held). The PWA sends it back to the assistant
   * as a data-framed turn so it follows up. "" when nothing ran. */
  outcome: string;
}

export type RetentionAction = "archive" | "delete";

/** The retention choices the Settings tab offers; the server and database hold the same set. */
export const RETENTION_DAYS = [null, 365, 90, 30, 7] as const;

/** A chat's own settings the Settings tab changes; a field left out is left alone. */
export interface SessionPolicy {
  retention_days?: number | null;
  retention_action?: RetentionAction;
  past_chats_never?: boolean;
  future_tasks_policy?: FutureTasksPolicy;
  future_tasks_listed?: boolean;
  health_stats?: boolean;
  food_log?: boolean;
  location_access?: boolean;
  read_aloud?: boolean;
  favorite?: boolean;
}

/** The owner's tap on the health statistics card: this reply only, or the whole chat. */
export type HealthStatsAnswer = "once" | "chat";

export type FutureTasksPolicy = "ask" | "yes" | "never";

/** A Chats row's watch pill: how many open watches, the word that matters most of them, and
 *  the soonest-ending running one's start and end for its ring and time left. */
export interface WatchPill {
  count: number;
  state: "failing" | "pushed" | "watching" | "paused" | "asking";
  started_at: string;
  expires_at: string;
}
