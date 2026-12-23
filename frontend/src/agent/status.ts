// Derive a one-line "what's the agent doing right now" status from the live
// transcript, for the indicator above the composer. Pure so it's unit-testable;
// the view (AgentStatusLine in FullBrainSurface) just renders the result.

import type { ModelLoad } from "../api/client";
import type { DraftCall, TranscriptMessage } from "./transcript";

export type AgentStatusKind =
  | "thinking"
  | "tool"
  | "answering"
  | "done"
  | "error"
  | "waiting"
  | "loading";

export interface AgentStatus {
  kind: AgentStatusKind;
  /** Plain leading text. */
  label: string;
  /** Emphasized tail — the tool's object ("your notes"), rendered stronger. On a
   * `waiting` status this carries the live countdown (e.g. "0:54"); on a `loading` one,
   * the name of the model coming onto the box. */
  emphasis?: string;
  /** `loading` only: the fraction of the weights read in (0..1), or null when the gateway
   * gives no parseable figure — rendered as a bare "loading…" rather than as 0%. */
  percent?: number | null;
  /** `loading` only: when the load started, so the line counts up from the LOAD's own
   * clock. The view's phase timer anchors to the phase it replaced (a turn that has been
   * "thinking" for two minutes), which would open this line mid-count on a load that
   * began a second ago. */
  sinceMs?: number;
  /** Identity of the live turn, so the status line can reset its per-turn timer at a
   * turn boundary. Steady across a turn's phases (thinking → tool → answering) and
   * distinct across turns — a new turn appends messages, so the message count changes
   * exactly there. Scoped by the session id so it is also distinct ACROSS conversations:
   * the message-index alone collides (every conversation's first turn is index 1), which
   * left the timer anchored to a prior conversation's start when the status line (which
   * persists across conversation switches) failed to re-anchor. Absent only when a status
   * is built by hand (tests). */
  turnKey?: string;
  /** When the live turn began (`Date.now()` scale): the owner's send, or for a turn this
   * screen attached to, back-dated by the server's own elapsed figure. The turn total counts
   * from here rather than from when the status line first saw the turn, because the line
   * mounts afresh whenever the owner leaves the chat or the PWA and comes back, and a count
   * anchored to that mount restarted from 0s mid-turn (owner, 2026-12-21). */
  turnStartedAt?: number;
}

// Friendly verb + object per tool (names come from the agent registry). Anything
// unmapped falls back to a generic so a new tool still reads sensibly.
const TOOL_LABELS: Record<string, { label: string; emphasis?: string }> = {
  search: { label: "Searching", emphasis: "your notes" },
  read_note: { label: "Reading", emphasis: "a note" },
  read_entity: { label: "Reading", emphasis: "an entity" },
  find_entity: { label: "Looking up", emphasis: "an entity" },
  relate: { label: "Following", emphasis: "a relationship" },
  recall: { label: "Recalling", emphasis: "past notes" },
  memory_read: { label: "Reading", emphasis: "memory" },
  memory_edit: { label: "Updating", emphasis: "its scratchpad" },
  remember: { label: "Staging", emphasis: "a memory change" },
  propose_correction: { label: "Staging", emphasis: "a proposal" },
  // The note conversation's own verbs. Without these a live note pass reads "Using
  // resolve_entity" — the raw tool name, in the one place the owner watches the agent
  // work on his own note (AGENT_INGEST_REWRITE §3b I4). The three sets of §3 are the
  // ROSTER this map is gated against (`backend/tests/unit/test_live_phase_labels.py`):
  // every verb a note conversation can run has a line here, on the unattended pass and
  // on the owner's reply turn alike, because the reply turn is the one he is watching
  // hardest. The gate is deliberately scoped to those sets rather than to all 124 tool
  // sidecars — a whole-roster assertion would demand ~114 labels nobody has written and
  // land red, and a gate that lands red is a gate that gets skipped.
  resolve_entity: { label: "Working out", emphasis: "who the note means" },
  close_reading: { label: "Recording", emphasis: "what the note says" },
  ask_owner: { label: "Asking", emphasis: "you a question" },
  current_time: { label: "Checking", emphasis: "the date" },
  wait: { label: "Waiting", emphasis: "before trying again" },
  reminder: { label: "Setting", emphasis: "a reminder" },
  assert_fact: { label: "Recording", emphasis: "one more thing" },
  correct_fact: { label: "Correcting", emphasis: "a fact" },
  merge_entities: { label: "Staging", emphasis: "a merge" },
  prefs_write: { label: "Updating", emphasis: "your standing instructions" },
};

// A Coder session's ACP tool kinds (`coder.<kind>`), kept apart from TOOL_LABELS because
// they are not backend tools and the live-phase gate reads that map against the roster.
const CODER_PHASES: Record<string, { label: string; emphasis: string }> = {
  "coder.read": { label: "Reading", emphasis: "files" },
  "coder.edit": { label: "Editing", emphasis: "files" },
  "coder.delete": { label: "Deleting", emphasis: "files" },
  "coder.move": { label: "Moving", emphasis: "files" },
  "coder.search": { label: "Searching", emphasis: "the code" },
  "coder.execute": { label: "Running", emphasis: "a command" },
  "coder.think": { label: "Thinking", emphasis: "it through" },
  "coder.fetch": { label: "Fetching", emphasis: "a page" },
  "coder.switch_mode": { label: "Switching", emphasis: "mode" },
  "coder.other": { label: "Working", emphasis: "in the sandbox" },
  // Not an ACP kind: the translator's row for OpenCode compacting its context.
  "coder.compact": { label: "Summarizing", emphasis: "the conversation" },
};

function toolStatus(name: string): AgentStatus {
  const coder = CODER_PHASES[name];
  if (coder) return { kind: "tool", ...coder };
  const mapped = TOOL_LABELS[name];
  if (mapped) {
    return mapped.emphasis
      ? { kind: "tool", label: mapped.label, emphasis: mapped.emphasis }
      : { kind: "tool", label: mapped.label };
  }
  // Connector tools are registered as `lookup_<thing>`; show the thing.
  if (name.startsWith("lookup_")) {
    return { kind: "tool", label: "Checking", emphasis: name.slice(7).replace(/_/g, " ") };
  }
  return { kind: "tool", label: "Using", emphasis: name };
}

/** The status of a tool call the model is still writing: "Writing canvas · 12.3k chars", with
 * "· call 3" once calls before it in the round are whole. */
export function draftStatus(draft: DraftCall): AgentStatus {
  const before = draft.written?.length ?? 0;
  return {
    kind: "tool",
    label: "Writing",
    emphasis: `${draft.name || "a tool call"} · ${charCount(draft.chars)}${before > 0 ? ` · call ${before + 1}` : ""}`,
  };
}

/** "840 chars", "12.3k chars". */
export function charCount(n: number): string {
  return n < 1000 ? `${n} chars` : `${(n / 1000).toFixed(1)}k chars`;
}

// A turn that stopped for a guardrail/error reason rather than finishing cleanly.
const STOP_LABELS: Record<string, string> = {
  budget: "Stopped — hit the budget",
  max_steps: "Stopped — too many steps",
  too_many_errors: "Stopped — tools kept failing",
  // The model's one-step output cap ran out, usually mid-thought on a very long ask. Without a
  // label the turn read as a clean "Answered" with no answer under it.
  max_tokens: "Stopped — ran out of room for one reply; ask it to continue",
  // The router stopped a long reply that had started repeating itself word for word.
  repetition: "Stopped — the model was repeating itself",
  context_overflow:
    "This model ran out of context — raise its window in Settings or start a new chat",
  kv_pool_busy: "The model's memory is busy — try again shortly",
  // The hard turn wall-clock ended it (`api/agent.py`), work and all.
  turn_timeout: "Stopped — the turn ran past its time limit",
  error: "Something went wrong",
  refused: "Not sent",
};

/** What a settled turn that ended on a failure says on the turn itself, or null for a turn that
 * finished, was stopped by the owner, or failed in a way its own note already reports (a loop's
 * `LoopNote`). The status line says it too, but only for the newest turn, and only while the
 * owner is looking at it: a jerv turn that ran out of engine memory read as a finished answer
 * with no answer in it (2026-12-23). On the newest turn the two say the same words, on purpose:
 * the status line goes once the owner sends again, and the turn's own note stays. */
export function stopNote(stop: string | undefined): string | null {
  if (!stop || stop === "repetition" || stop === "refused") return null;
  return STOP_LABELS[stop] ?? null;
}

/** The status of the live turn's current phase, without its turn identity. */
function phaseStatus(last: TranscriptMessage): AgentStatus {
  if (last.streaming) {
    const running = last.tools.find((t) => t.ok === undefined);
    // A multi-phase tool streams a live phase label ("Analyzing frame 12/30") — show
    // that instead of the generic verb so the owner sees real progress, not a freeze.
    if (running?.progress?.label) return { kind: "tool", label: running.progress.label };
    if (running) return toolStatus(running.name);
    // A call still being written: its tool and how long it has grown, so a long argument
    // reads as work moving rather than a frozen "Thinking".
    if (last.draftCall) return draftStatus(last.draftCall);
    if (last.text) return { kind: "answering", label: "Writing the answer" };
    return { kind: "thinking", label: "Thinking it through" };
  }

  const stop = last.stopReason;
  // A user-initiated Stop is calm (a "done" register), not the red error the
  // guardrail/error reasons get.
  if (stop === "stopped") return { kind: "done", label: "Stopped" };
  // `ask_owner` ended the turn on purpose (a note conversation with an open question).
  // Neither an error nor a finished answer — the turn is over and the next move is the
  // owner's, which is exactly what "waiting" says.
  if (stop === "awaiting_owner") return { kind: "waiting", label: "Waiting on your answer" };
  // `plan` ended the turn on a draft: nothing is worked until the owner approves it.
  if (stop === "awaiting_approval") return { kind: "waiting", label: "Waiting on your approval" };
  if (stop && STOP_LABELS[stop]) return { kind: "error", label: STOP_LABELS[stop] };
  // Clean finish — a quiet confirmation with how many tools it used.
  const used = last.tools.filter((t) => t.name !== "queued").length;
  return {
    kind: "done",
    label: used ? `Answered · ${used} tool${used > 1 ? "s" : ""} used` : "Answered",
  };
}

/** The between-steps status for a working plan: while a continuation is armed but not yet
 * firing, the status line shows this instead of the settled "Answered" — an owner-visible,
 * interruptible countdown to the next auto-step (JERV_PLANNING_TOOL_PLAN.md §2 issue). The
 * countdown ("m:ss") rides `emphasis` so the view renders it emphasized, like a tool object.
 * Built here (not by `agentStatus`, which reads only the transcript) and passed in by the
 * surface, which owns the live plan state. */
export function planWaitingStatus(countdown: string): AgentStatus {
  return { kind: "waiting", label: "Starting next step in", emphasis: countdown };
}

/** What the BOX is doing, when that outranks what the turn is doing: a model is being
 * read into memory, and until it is there no turn can move.
 *
 * This is the line's honesty fix. A cold 120B takes the better part of a minute to load,
 * and for every second of it the transcript-derived status said "Thinking it through" with
 * a climbing timer — the agent looking hung, while the box was in fact doing the heaviest
 * work it ever does. Built here rather than by `agentStatus`, which reads only the
 * transcript, and passed in by the surface (like the plan countdown) because the load is a
 * property of the box, not of the conversation: it shows with no turn running at all, which
 * is exactly the case where nothing else on the chat screen would explain the wait.
 *
 * `model` is the served name the box knows it by — the same string the vitals event list
 * shows — so the owner reading both surfaces sees one name, not two. */
export function modelLoadStatus(
  model: string,
  percent: number | null,
  sinceMs: number,
  what: "model_load" | "prefill" = "model_load",
  reading?: string | null,
  compacting = false,
): AgentStatus {
  // A prefill names no model on purpose. "Loading gpt-oss-120b" answers "why is nothing
  // happening" — the model is not there yet. Once it IS there and the wait is the prompt
  // being eaten, the model's name explains nothing and what is being eaten is the thing to
  // name — which is only "your prompt" on the first round. Every later round of a tool loop
  // is cached except the result that just came back, so a 30 s wait after a fetch is the box
  // reading the page, and the box says so (`reading`). Falls back to the prompt for a box
  // that predates the field. A turn that compacted its chat re-reads most of it, minutes on a
  // long one, and "your prompt" would make that wait look like a hang (`compactingPrefill`).
  if (what === "prefill" && compacting) {
    return { kind: "loading", label: "Compacting", emphasis: "a long chat", percent, sinceMs };
  }
  return what === "prefill"
    ? { kind: "loading", label: "Reading", emphasis: reading || "your prompt", percent, sinceMs }
    : { kind: "loading", label: "Loading", emphasis: model, percent, sinceMs };
}

/** The box's load as this chat should see it. A model load is the whole box's (nothing moves
 * until the weights are in), but a prefill is one run's wait, and the box reports its newest
 * from anywhere: a 05:00 scheduled task's "what gmail_search returned" once showed over the
 * owner's open music-video chat. So a prefill shows only in the chat that owns it, found among
 * all that are running: with helpers reading too, the newest is often one of theirs. An older
 * box sends no owner, and its prefill shows as before. */
export function loadForChat(
  load: ModelLoad | null | undefined,
  sessionId: string | undefined,
): ModelLoad | null {
  if (!load) return null;
  if (load.kind !== "prefill" || load.ref === undefined) return load;
  if (sessionId === undefined) return null;
  const own = `chat:${sessionId}`;
  return [load, ...(load.others ?? [])].find((l) => l.ref === own) ?? null;
}

/** Whether the live turn compacted its chat and has not yet produced anything — so a prefill
 * showing now is that turn's first read, the one the compaction made long. Every later round
 * reads only what came back, and gets the ordinary label. */
export function compactingPrefill(messages: TranscriptMessage[]): boolean {
  const last = messages[messages.length - 1];
  return (
    !!last &&
    last.role === "assistant" &&
    last.streaming &&
    !!last.compacted &&
    !last.text &&
    !last.reasoning &&
    last.tools.length === 0
  );
}

/** The current agent status, or null when idle (nothing to show). Reads only the
 * live (last) assistant turn. `sessionId` scopes the turn identity to the conversation
 * so the timer re-anchors when you switch chats (see `turnKey`). */
export function agentStatus(messages: TranscriptMessage[], sessionId?: string): AgentStatus | null {
  const last = messages[messages.length - 1];
  if (!last || last.role !== "assistant") return null;
  // Tag the phase with the turn's identity so the view resets its turn timer at each
  // boundary. The last message's index is steady across the turn and bumps when the
  // next turn's user+assistant pair is appended; the session id keeps two conversations'
  // same-index turns from colliding.
  const turnKey = `${sessionId ?? ""}#${messages.length - 1}`;
  return last.startedAt === undefined
    ? { ...phaseStatus(last), turnKey }
    : { ...phaseStatus(last), turnKey, turnStartedAt: last.startedAt };
}
