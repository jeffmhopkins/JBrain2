// The Full Brain transcript model and its streaming reducer. Pure so the reducer
// is unit-testable and shared between the hook (which drives it) and the view
// (which renders it). Text deltas accumulate into the live assistant bubble;
// tool calls/results become activity rows and tool_view payloads collect for the
// component registry.

import type { CardAnswerKind } from "./cardAnswers";
import type {
  ChatAttachment,
  ChatEvent,
  EntityRef,
  FactWrite,
  MessageRef,
  PlanEntry,
  ProposalRef,
  RelayNote,
  TurnMarker,
  ViewPayload,
  WebSource,
} from "./types";
import { STEP_VIEWS } from "./views/registry";

/** A source note a tool surfaced, ready for a card: id to open, domain for the
 * dot, text for the line. */
export interface SourceRef {
  noteId: string;
  domain: string;
  text: string;
}

/** One sub-agent child in a `spawn_subagent` fan, folded from the `subagent_*`
 * events (docs/archive/SUBAGENT_SPAWNING_PLAN.md, Wave S3). Persona is a neutral tag; the
 * glyph color comes from `status` (steel=running, green=done, rose=failed). */
export interface SubagentChild {
  childId: string;
  persona: string;
  label: string;
  depth: number;
  /** The live working word while running ("researching"), the stop reason once settled. */
  phase: string;
  status: "running" | "done" | "failed";
  /** The child's ReAct step so far — shown as live movement ("· N steps") while running. */
  step?: number;
  /** What a builder's running tool reports of itself ("Queued 2nd for a render",
   * "Rendering 40%"); cleared when the tool returns. */
  activity?: string | undefined;
  /** The child's answer (or its error / truncation note), shown on expand. */
  summary?: string;
  stopReason?: string;
  /** Live-streamed answer tokens while the child works (cleared/superseded by
   * `summary` once it settles) — the fan's live mini-transcript. */
  liveText?: string;
  /** The child's reasoning AND tool calls in arrival order — one interleaved stream so
   * the fan can render a tool call where it happened inside the thinking (heavy tool use
   * folds away with the collapsible trace instead of piling into a separate flat list). */
  liveTrace?: SubagentTraceItem[];
  /** The child's live context fill (latest model call's prompt+output) and its model's
   * window — drives the per-row context meter. Set from `subagent_usage`; absent until
   * the child's first model call reports usage. */
  usedTokens?: number;
  contextWindow?: number;
  /** Staged-fan placement (feeding waves): the child's wave (0-based; 0/undefined for a
   * flat fan) and the earlier-wave producers fed into it — so the live fan groups rows by
   * wave and draws the "← fed by …" edge as it runs, not only in the final synthesis card. */
  wave?: number;
  fedFrom?: string[];
}

/** One tool step a child took (web_search/web_fetch), shown in the child's frame. */
export interface SubagentToolStep {
  name: string;
  arg: string;
  ok: boolean;
  /** The card it made, live only (a working builder's chat shows it as it lands). */
  view?: ViewPayload;
}

/** One item in a child's interleaved live trace: a run of reasoning text, or a tool
 * call injected at the point it occurred. */
export type SubagentTraceItem =
  | { kind: "reasoning"; text: string }
  | ({ kind: "tool" } & SubagentToolStep);

/** The live fan under a `spawn_subagent` tool call: its children plus the shared
 * tree-budget snapshot driving the in-chat meter. */
export interface SubagentFan {
  children: SubagentChild[];
  treeSpent: number;
  treeBudget: number;
}

export interface ToolActivity {
  id: string;
  name: string;
  /** undefined while the call is in flight; set when its result arrives. */
  ok?: boolean;
  /** A sub-agent fan this call launched — present only on a `spawn_subagent` step. */
  fan?: SubagentFan;
  /** The arguments the call went out with — kept so a step can show what it
   * actually searched/read when its detail is expanded. */
  args?: Record<string, unknown>;
  summary?: string;
  /** Structured notes the tool surfaced, sent with the result event. */
  sources?: SourceRef[];
  /** Web pages a jerv internet tool reached — favicon citation chips. */
  webSources?: WebSource[];
  /** A Proposal this tool staged (a "Review proposal" chip). */
  proposal?: ProposalRef;
  /** Entities this tool resolved (tappable chips). */
  entities?: EntityRef[];
  /** Graph writes this tool made — the D3 "entity modified" rung of the step. */
  facts?: FactWrite[];
  /** The call asserted only a prefix of what it was given (D3's `truncated`). */
  truncated?: boolean;
  /** The handler's one-line answer for the Worked row (`ToolResultEvent.result_brief`). */
  result?: string;
  /** This call's registered view, when it is one that renders inside the STEP rather than
   * in the bubble (`STEP_VIEWS`) — the code listing a `run_python` step expands to. */
  view?: ViewPayload;
  /** A Coder edit's `diff` views, one per file it changed, in arrival order. A list rather
   * than `view` because one ACP update can carry several files' diffs for the same call. */
  diffs?: ViewPayload[];
  /** Live progress for an in-flight tool — image gen's sampler step/total + sharpening
   * preview, or a multi-phase tool's text `label` ("Analyzing frame 12/30"). Set by
   * `tool_progress`, cleared when the result lands (the final view then renders). */
  progress?: {
    step: number;
    total: number;
    preview?: string;
    label?: string;
    /** The run's own ordered stage names (the `briefing` engine's Gather/Read/Write), so the
     * progress rail draws the engine's real phases instead of a hardcoded list; absent for the
     * pipeline (the rail falls back to its canonical stage list). */
    phases?: string[];
    /** The writer's thinking so far (the briefing engine streams it as deltas during a long
     * think), shown as a collapsible disclosure in the active phase; absent where none came. */
    reasoning?: string;
  };
  /** The last live preview frame, kept after the result settles so the final image
   * view can show it as a placeholder until the full-res image loads — no blank gap
   * between "finalizing" and the rendered image. Live-only (absent on reopen). */
  preview?: string;
  /** The answer-text length when this tool was called — the point the turn's prose
   * splits around it. An image turn uses it to render preamble → image → reply as
   * three messages; set live and persisted so reopen splits the same way. */
  textOffset?: number;
  /** The reasoning-trace length when this tool was called — the point it falls inside
   * the thinking. The "Thinking" disclosure interleaves the call there (like a
   * sub-agent's trace); set live and persisted so reopen interleaves the same way. */
  reasoningOffset?: number;
}

/** An untagged verdict's kind. An older server sent both checks without a `kind`, so it is
 * read off the claims: the arithmetic check's are bare numbers ("252.7", "5,030.40"), the
 * grounding check's are sentences. No claims at all carries no flags, so either is safe. */
export function verdictKind(claims: readonly string[]): Verdict["kind"] {
  return claims.length > 0 && claims.every((c) => /^[\d.,\u202f\u00a0]+$/.test(c.trim()))
    ? "arithmetic"
    : "grounding";
}

/** Reflexion's verdict on this turn — present only when the verifiers flagged
 * something (a passing/absent verdict leaves the message unflagged). Drives the
 * inline "unverified" flags on the ungrounded answer sentences. */
export interface Verdict {
  passed: boolean;
  score: number;
  issues: string[];
  ungroundedClaims: string[];
  /** Which check flagged the turn — it decides the flag's reason and what it anchors on,
   * and whether a KB-blind persona's surface shows it at all (see `mdFlags`). */
  kind: "grounding" | "arithmetic";
}

/** The tool call the model is writing right now: its arguments so far, kept as a bounded
 * tail (a runaway argument can be hundreds of kilobytes) plus the true length. */
export interface DraftCall {
  index: number;
  name: string;
  chars: number;
  tail: string;
  /** Characters appended to `tail` over the draft's life, trimmed front included: the PWA
   * paces its reveal on this count, since the trimmed tail's front is not stable. */
  typed: number;
  /** The round's calls written before this one, which wait to run until the round ends: each
   * keeps its own line above the live one, since a header that only named the newest call
   * read as each call wiping the last (owner, 2026-12-20). Omitted for the round's first. */
  written?: readonly WrittenCall[];
}

/** A call of the round whose arguments are whole, waiting with the others to run. */
export interface WrittenCall {
  name: string;
  chars: number;
}

/** How much of a draft call's arguments the transcript keeps for its live preview. Past it,
 * the front half is dropped at once, so the window reflows rarely: trimming a little off the
 * front on every delta rewrapped the whole wrapped paragraph each time, and the owner saw the
 * window's four lines replaced instead of scrolling (2026-12-15). */
export const DRAFT_TAIL_CHARS = 24_000;

function trimDraft(tail: string): string {
  if (tail.length <= DRAFT_TAIL_CHARS) return tail;
  const kept = tail.slice(-DRAFT_TAIL_CHARS / 2);
  // Start on a line the argument began, when it has one, so the kept text reads whole.
  const line = kept.search(/\\n|\n/);
  return line >= 0 && line < 2000 ? kept.slice(line).replace(/^(\\n|\n)/, "") : kept;
}

export interface TranscriptMessage {
  role: "user" | "assistant";
  text: string;
  tools: ToolActivity[];
  views: ViewPayload[];
  streaming: boolean;
  stopReason?: string;
  /** The model's reasoning trace (gpt-oss/GLM), accumulated from `reasoning_delta`
   * and replayed from storage. Empty for non-reasoning turns. */
  reasoning: string;
  /** True while a reasoning phase is streaming — drives the live "Thinking…" state; flips
   * false on the next answer token (or `done`), and back on if reasoning resumes. */
  thinking: boolean;
  /** The tool call being written now (`tool_call_delta`), shown as it grows; cleared when
   * the whole call lands as `tool_call`, or when the turn settles. Live-only. */
  draftCall?: DraftCall | undefined;
  /** Rounds the router stopped for repeating themselves this turn (`loop_stopped`): each is
   * reported on the turn (`LoopNote`), the first retried, a second ending the turn. Live-only;
   * a reopened turn that ended on a loop says so through `stopReason`. */
  loops?: number;
  /** Why the latest of those rounds was stopped, and whether the turn gave up on it. */
  loopCause?: "repetition" | "cut_off";
  loopGaveUp?: boolean;
  /** Reflexion's flag on this turn — absent until a `verdict` event lands. */
  verdict?: Verdict;
  /** Neutral provenance: the turn answered from the model's own knowledge with no
   * retrieval — set when a `general_knowledge` event lands (mutually exclusive with
   * `verdict`). Drives the calm "not your notes" footer chip. */
  generalKnowledge?: boolean;
  /** This turn's render compacted the chat (`history_compacted`), so its first prompt read is
   * the engine re-reading most of it. Live-only: drives the status line, never persisted. */
  compacted?: boolean;
  /** A Coder turn's plan as it stands now: each `plan` event replaces the last whole. */
  plan?: PlanEntry[];
  /** Set on a turn the approved plan started by itself after its pause between steps, or a
   * reminder started when it went off: the chat draws a divider above it. */
  continuation?: TurnMarker;
  /** Files the owner attached to this (user) turn — rendered as compact chips
   * inside the bubble, above the text. Empty/absent on assistant turns. */
  attachments?: ChatAttachment[];
  /** When this assistant turn began, as `Date.now()` on this device — the owner's send (or,
   * on a reattach, the send back-dated by the server's elapsed figure). Client-only. */
  startedAt?: number;
  /** The turn's total wall time in ms (send → settle): stamped at `done` from `startedAt`,
   * or replayed from the transcript's `elapsed_ms`. Drives the settled "Thought for …". */
  elapsedMs?: number;
  /** An assistant turn's mid-turn messages from the owner, in the order sent: each waits until
   * jerv's next tool step reads it (`owner_note_read`). */
  notes?: MidTurnNote[];
  /** A user turn that was sent mid-turn but reached jerv only after that turn had ended,
   * so it started this one instead. Live-only. */
  lateNote?: boolean;
  /** The turn's place in the chat (`seq`), once it is known: a reloaded turn's. A quote of
   * a message sent this session rides its words instead, which the box matches. */
  seq?: number;
  /** When the turn was written (ISO 8601); a live turn's is its send time. */
  at?: string;
  /** What an owner message quotes or corrects (the message menu), drawn as hooks above it. */
  refs?: MessageRef[];
  /** The owner edited this message and it was answered again. */
  edited?: boolean;
  /** A user turn an approval card's tap started (`cardAnswers.ts`): no bubble is drawn for it,
   * since the owner never typed it; the card shows what was chosen. */
  cardAnswer?: CardAnswerKind;
}

/** One message the owner sent while jerv was working. Times are ms since the epoch. */
export interface MidTurnNote {
  id: string;
  text: string;
  sentAt: number;
  /** When jerv's turn took it in; absent while it waits. */
  readAt?: number;
  /** The tool call whose result carried it to jerv: the turn is drawn split there
   * (`splitAtNotes`). Absent while it waits, and on a note read before this was kept. */
  readOn?: string;
  /** Sent from this device, so this device sends it on if jerv never reads it (another
   * device watching the same turn only shows it). */
  local?: boolean;
  /** The files it carried to jerv, as chips on its bubble. */
  files?: ChatAttachment[];
  /** Not the owner's: another chat's message or reply, read at this step. */
  relay?: RelayNote;
}

/** One piece of an assistant turn drawn around the owner's mid-turn messages: what jerv did
 * up to the step that read them, then those messages, and so on, so the chat reads in the
 * order it happened (owner 2026-12-21). */
export interface TurnPart {
  message: TranscriptMessage;
  /** The notes read on this part's last step, drawn after it. */
  notes: MidTurnNote[];
}

/** An assistant turn cut at each step that read a mid-turn message. A part's tools keep
 * their offsets into its own text and thinking. The last part keeps what belongs to the
 * whole turn (its stop, verdict, timing, unread notes); the earlier ones are settled. One
 * part, holding the turn as it is, when no note was read on a step of it. */
export function splitAtNotes(m: TranscriptMessage): TurnPart[] {
  const notes = m.notes ?? [];
  const index = new Map(m.tools.map((t, i) => [t.id, i]));
  const cuts = [
    ...new Set(
      notes.flatMap((n) => {
        const at = n.readOn === undefined ? undefined : index.get(n.readOn);
        // A cut at the newest step leaves a tail with no step yet: it is what jerv writes
        // next, which belongs under the note.
        return at === undefined ? [] : [at];
      }),
    ),
  ].sort((a, b) => a - b);
  if (m.role !== "assistant" || cuts.length === 0) return [{ message: m, notes }];
  const parts: TurnPart[] = [];
  let from = 0;
  let textFrom = 0;
  let reasoningFrom = 0;
  const bounds = [...cuts, m.tools.length - 1];
  bounds.forEach((last, k) => {
    const final = k === bounds.length - 1;
    const tools = m.tools.slice(from, last + 1);
    // The text and thinking up to the call of the step that read the note: it was the
    // round's last call, so all the round wrote came before it, and what follows was
    // written after the note.
    const at = m.tools[last];
    const textTo = final ? m.text.length : clampTo(at?.textOffset, textFrom, m.text.length);
    const reasoningTo = final
      ? m.reasoning.length
      : clampTo(at?.reasoningOffset, reasoningFrom, m.reasoning.length);
    const ids = new Set(tools.map((t) => t.id));
    const shifted = tools.map((t) => ({
      ...t,
      ...(t.textOffset !== undefined ? { textOffset: Math.max(0, t.textOffset - textFrom) } : {}),
      ...(t.reasoningOffset !== undefined
        ? { reasoningOffset: Math.max(0, t.reasoningOffset - reasoningFrom) }
        : {}),
    }));
    const base: TranscriptMessage = {
      ...m,
      text: m.text.slice(textFrom, textTo),
      reasoning: m.reasoning.slice(reasoningFrom, reasoningTo),
      tools: shifted,
      // A view with no call of its own (or one this turn does not list) goes at its end.
      views: m.views.filter((v) =>
        v.tool_call_id && index.has(v.tool_call_id) ? ids.has(v.tool_call_id) : final,
      ),
    };
    const lastId = m.tools[last]?.id;
    const here = notes.filter((n) =>
      final ? !cuts.some((c) => m.tools[c]?.id === n.readOn) : n.readOn === lastId,
    );
    parts.push({ message: final ? base : settledPart(base), notes: here });
    from = last + 1;
    textFrom = textTo;
    reasoningFrom = reasoningTo;
  });
  return parts;
}

function clampTo(at: number | undefined, lo: number, hi: number): number {
  return at === undefined ? lo : Math.min(hi, Math.max(lo, at));
}

// An earlier part is over: it streams nothing more and carries none of the turn's ending.
function settledPart(m: TranscriptMessage): TranscriptMessage {
  const {
    stopReason: _s,
    verdict: _v,
    generalKnowledge: _g,
    elapsedMs: _e,
    loops: _l,
    loopCause: _c,
    loopGaveUp: _gu,
    draftCall: _d,
    notes: _n,
    // A Coder plan heads the turn once, on its last piece.
    plan: _p,
    ...rest
  } = m;
  return { ...rest, streaming: false, thinking: false };
}

/** Add a just-sent mid-turn message to the live turn, waiting to be read. */
export function addWaitingNote(
  messages: TranscriptMessage[],
  note: { id: string; text: string; sentAt: number; local?: boolean; files?: ChatAttachment[] },
): TranscriptMessage[] {
  const last = messages[messages.length - 1];
  if (!last || last.role !== "assistant") return messages;
  // A read event can beat the POST's answer back: then the note is already here.
  if (last.notes?.some((n) => n.id === note.id)) return messages;
  return [...messages.slice(0, -1), { ...last, notes: [...(last.notes ?? []), note] }];
}

/** A buffer replaced from the stored transcript keeps the unread notes the old one held:
 * the server never stores them, and they are still to be sent. */
export function carryUnreadNotes(
  next: TranscriptMessage[],
  prev: TranscriptMessage[] | undefined,
): TranscriptMessage[] {
  const [, unread] = takeUnreadNotes(prev ?? []);
  const last = next[next.length - 1];
  if (unread.length === 0 || !last || last.role !== "assistant") return next;
  const kept = (last.notes ?? []).filter((n) => !unread.some((u) => u.id === n.id));
  return [...next.slice(0, -1), { ...last, notes: [...kept, ...unread] }];
}

/** The settled last turn's notes that jerv never read (only this device's, with `local`),
 * and the buffer without them. */
export function takeUnreadNotes(
  messages: TranscriptMessage[],
  { local = false }: { local?: boolean } = {},
): [TranscriptMessage[], MidTurnNote[]] {
  const last = messages[messages.length - 1];
  const taken = (n: MidTurnNote) => n.readAt === undefined && (!local || n.local === true);
  const unread = last?.notes?.filter(taken) ?? [];
  if (!last || unread.length === 0) return [messages, []];
  const read = last.notes?.filter((n) => !taken(n)) ?? [];
  const { notes: _all, ...rest } = last;
  const kept: TranscriptMessage = read.length ? { ...rest, notes: read } : rest;
  return [[...messages.slice(0, -1), kept], unread];
}

export function userMessage(text: string, attachments?: ChatAttachment[]): TranscriptMessage {
  return {
    role: "user",
    text,
    tools: [],
    views: [],
    streaming: false,
    reasoning: "",
    thinking: false,
    ...(attachments?.length ? { attachments } : {}),
  };
}

export function streamingAssistant(startedAt?: number): TranscriptMessage {
  return {
    role: "assistant",
    text: "",
    tools: [],
    views: [],
    streaming: true,
    reasoning: "",
    thinking: false,
    ...(startedAt !== undefined ? { startedAt } : {}),
  };
}

/** Append a run of reasoning text to a child's interleaved trace, coalescing into the
 * trailing reasoning item so consecutive deltas read as one paragraph (a tool call
 * between them is what starts a fresh reasoning run). */
function appendReasoning(
  trace: SubagentTraceItem[] | undefined,
  text: string,
): SubagentTraceItem[] {
  const items = trace ?? [];
  const last = items[items.length - 1];
  if (last && last.kind === "reasoning") {
    return [...items.slice(0, -1), { kind: "reasoning", text: last.text + text }];
  }
  return [...items, { kind: "reasoning", text }];
}

/** A child referenced by a `subagent_*` event before (or without) its `subagent_spawned`
 * frame — a reconnect that resumed mid-fan, or a frame evicted from the live buffer.
 * Rather than drop the row, materialize a minimal placeholder; `subagent_spawned` upserts
 * the real persona/label by child_id if/when it arrives. */
function placeholderChild(childId: string): SubagentChild {
  return {
    childId,
    persona: "research",
    label: "sub-agent",
    depth: 1,
    phase: "working…",
    status: "running",
  };
}

/** Apply `fn` to child `childId` under the `toolCallId` spawn step, LAZILY creating the
 * fan and a placeholder child if missing — so a `subagent_*` event whose `subagent_spawned`
 * never arrived (reconnect / evicted frame) updates a real row instead of silently
 * no-op'ing (the old handlers gated on `t.fan` && an existing child and dropped it). */
function withFanChild(
  tools: ToolActivity[],
  toolCallId: string,
  childId: string,
  fn: (c: SubagentChild) => SubagentChild,
  fanPatch?: Partial<Pick<SubagentFan, "treeSpent" | "treeBudget">>,
): ToolActivity[] {
  return tools.map((t) => {
    if (t.id !== toolCallId) return t;
    const fan = t.fan ?? { children: [], treeSpent: 0, treeBudget: 0 };
    const has = fan.children.some((c) => c.childId === childId);
    const children = has
      ? fan.children.map((c) => (c.childId === childId ? fn(c) : c))
      : [...fan.children, fn(placeholderChild(childId))];
    return { ...t, fan: { ...fan, ...fanPatch, children } };
  });
}

/** Fold one ChatEvent into the transcript, updating the live assistant turn (the
 * last message). */
/** `now` is the settle instant a `done` stamps the turn's total against (`startedAt`);
 * callers pass the wall clock, tests a fixed figure. */
export function applyEvent(
  messages: TranscriptMessage[],
  event: ChatEvent,
  now: number = Date.now(),
): TranscriptMessage[] {
  const last = messages[messages.length - 1];
  if (!last || last.role !== "assistant") return messages;
  const next: TranscriptMessage = { ...last };
  switch (event.type) {
    case "text_delta":
      next.text += event.text;
      // Answer text means no call is being written: a cut stream retried unstreamed can come
      // back as a plain answer, and its abandoned draft must not sit above it.
      next.draftCall = undefined;
      // The answer has begun — the thinking phase is over (the trace stays open till settle).
      next.thinking = false;
      break;
    case "reasoning_delta":
      next.reasoning += event.text;
      // Reasoning is live thinking whenever it arrives — also AFTER answer text has
      // streamed. A model that interleaves the two (Qwen Flash-Next narrates, thinks, then
      // narrates again) is thinking again here while its answer so far stays on screen.
      next.thinking = true;
      break;
    case "reasoning_reclassify":
      // The local (harmony) route streamed a tool-call round's leaked analysis into the
      // answer before the tool call was known; relocate that tail into the thinking trace.
      // `text` is exactly what was streamed this round, so it sits at the answer's end.
      if (next.text.endsWith(event.text)) {
        next.text = next.text.slice(0, next.text.length - event.text.length);
      }
      next.reasoning += event.text;
      // With the answer emptied back out, the "thinking" disclosure is live again.
      next.thinking = next.text === "";
      break;
    case "tool_call_delta": {
      const prev = next.draftCall;
      const same = prev?.index === event.index;
      // A round's next call goes on in the same window under a line naming it, rather than
      // replacing the window: two calls written back to back looked like one whose lines
      // were wiped (owner, 2026-12-15).
      const lead = !prev
        ? ""
        : same
          ? prev.tail
          : `${prev.tail}\n\n· ${event.name || "next call"}\n`;
      const tail = lead + event.text;
      const written =
        prev && !same
          ? [...(prev.written ?? []), { name: prev.name, chars: prev.chars }]
          : prev?.written;
      next.draftCall = {
        index: event.index,
        name: event.name || (same ? (next.draftCall?.name ?? "") : ""),
        chars: event.chars,
        tail: trimDraft(tail),
        typed: (prev?.typed ?? 0) + tail.length - (prev?.tail.length ?? 0),
        ...(written ? { written } : {}),
      };
      // `thinking` is left as it is: the trace shows the draft and opens for it on its own
      // (ActivityLine).
      break;
    }
    case "loop_stopped":
      next.loops = (next.loops ?? 0) + 1;
      next.loopCause = event.cause ?? "repetition";
      next.loopGaveUp = !event.retrying;
      // The looped round's call never ran; its draft goes with it.
      next.draftCall = undefined;
      break;
    case "tool_call":
      next.draftCall = undefined;
      next.tools = [
        ...next.tools,
        {
          id: event.id,
          name: event.name,
          // The prose streamed so far is this call's preamble; record where it ends so
          // an image turn can split into preamble → image → reply (see FullBrainSurface).
          textOffset: next.text.length,
          // The reasoning streamed so far is where this call falls in the thinking; record
          // it so the "Thinking" disclosure interleaves the tool there (see ActivityLine).
          reasoningOffset: next.reasoning.length,
          // Keep the arguments only when there are some — an empty object is noise
          // in the expanded detail.
          ...(Object.keys(event.arguments).length ? { args: event.arguments } : {}),
        },
      ];
      break;
    case "tool_call_patch":
      // The Coder agent relabels a running call in place (a read that learned its path, a
      // command that learned its kind); the row keeps its place and its result.
      next.tools = next.tools.map((t) => {
        if (t.id !== event.id) return t;
        const patched: ToolActivity = { ...t };
        if (event.name !== null) patched.name = event.name;
        if (event.arguments !== null) patched.args = event.arguments;
        return patched;
      });
      break;
    case "plan":
      next.plan = event.entries;
      break;
    case "tool_progress":
      // Update the in-flight tool's live preview; ignored if its call isn't known
      // yet (the tool_call always precedes its progress on the wire).
      next.tools = next.tools.map((t) => {
        if (t.id !== event.tool_call_id) return t;
        // A writer's deltas add to what this step has shown; a new step or a restart clears it.
        const kept =
          t.progress && t.progress.step === event.step && !event.restart ? t.progress : undefined;
        const preview = event.preview || (kept?.preview ?? "") + (event.preview_delta ?? "");
        const reasoning = (kept?.reasoning ?? "") + (event.reasoning_delta ?? "");
        return {
          ...t,
          progress: {
            step: event.step,
            total: event.total,
            ...(preview ? { preview } : {}),
            ...(event.label ? { label: event.label } : {}),
            ...(event.phases ? { phases: event.phases } : {}),
            ...(reasoning ? { reasoning } : {}),
          },
        };
      });
      break;
    case "tool_result": {
      const sources = (event.sources ?? []).map((s) => ({
        noteId: s.note_id,
        domain: s.domain,
        text: s.snippet,
      }));
      const extra = {
        ...(event.proposal ? { proposal: event.proposal } : {}),
        ...(event.entities?.length ? { entities: event.entities } : {}),
        ...(event.web_sources?.length ? { webSources: event.web_sources } : {}),
        ...(event.facts?.length ? { facts: event.facts } : {}),
        ...(event.truncated ? { truncated: true } : {}),
        ...(event.result_brief ? { result: event.result_brief } : {}),
        // The arguments as the TOOL recorded them, replacing what the model sent. It is
        // how `ask_owner`'s server-minted question ids reach this step at all, and the
        // live thread has to take them the same way a reopened one does — the backend
        // folds the same replacement into the persisted step, and a block rendered off
        // one and answered against the other posts ids `clarify._pair` drops.
        ...(event.args ? { args: event.args } : {}),
      };
      next.tools = next.tools.map((t) => {
        if (t.id !== event.tool_call_id) return t;
        // The result settled, so the live progress goes — but carry the last preview
        // frame forward so the final image view can hold it as a placeholder until the
        // full-res image loads (no blank gap between "finalizing" and the render).
        const { progress, ...rest } = t;
        const carried = progress?.preview ? { preview: progress.preview } : {};
        return { ...rest, ok: event.ok, summary: event.summary, sources, ...carried, ...extra };
      });
      break;
    }
    case "tool_view": {
      // A subagent_synthesis view is a SUPERSEDING roster: the fan re-emits it as each
      // child settles, then once more as the final result — all stamped with the same
      // spawn tool_call_id. Replace the prior roster for that call instead of stacking
      // every update as its own card (which showed "1 of 1", "2 of 2", "2 of 2" live; the
      // backend accumulator already supersedes, which is why a reopened session shows
      // one). Keyed by tool_call_id so a turn with two separate fans still shows two cards.
      if (event.view.view === "diff") {
        // One file per diff: a later update for the same path replaces that file's diff,
        // so an edit the agent revises reads once, as it ended.
        const payload = event.view;
        const path = payload.data.path;
        next.tools = next.tools.map((t) =>
          t.id === event.tool_call_id
            ? {
                ...t,
                diffs: [...(t.diffs ?? []).filter((d) => d.data.path !== path), payload],
              }
            : t,
        );
      } else if (event.view.view === "subagent_synthesis") {
        const tagged = { ...event.view, tool_call_id: event.tool_call_id };
        const kept = next.views.filter(
          (v) => !(v.view === "subagent_synthesis" && v.tool_call_id === event.tool_call_id),
        );
        next.views = [...kept, tagged];
      } else if (STEP_VIEWS.has(event.view.view)) {
        // A step view goes ON its call, not into the turn's view list: the step is where it
        // renders, and the bubble filters the same set out the other side.
        const payload = event.view;
        next.tools = next.tools.map((t) =>
          t.id === event.tool_call_id ? { ...t, view: payload } : t,
        );
      } else {
        // Stamped with its call so the bubble can set the card where that call ran.
        next.views = [...next.views, { ...event.view, tool_call_id: event.tool_call_id }];
      }
      break;
    }
    case "job_enqueued":
      next.tools = [
        ...next.tools,
        { id: event.job_id, name: "queued", ok: true, summary: event.summary },
      ];
      break;
    case "done":
      next.streaming = false;
      next.stopReason = event.stop_reason;
      // A call cut off mid-write (Stop, the output cap, a loop) never lands as `tool_call`.
      next.draftCall = undefined;
      // Wall time, send → settle — a turn that waited (a queued browse) counts the wait. Only
      // the first settle stamps it, so a late duplicate `done` can't stretch the figure.
      if (next.startedAt !== undefined && next.elapsedMs === undefined) {
        next.elapsedMs = Math.max(0, now - next.startedAt);
      }
      // The turn settled — a reasoning-only turn (no answer text) stops thinking now.
      next.thinking = false;
      // Settle any sub-agent still shown as running. A turn that ended — especially a
      // Stop/cancel, which cascades CancelledError into the fan and so emits no
      // per-child `subagent_done` — must not leave a child bouncing "running" forever.
      next.tools = next.tools.map((t) =>
        t.fan?.children.some((c) => c.status === "running")
          ? {
              ...t,
              fan: {
                ...t.fan,
                children: t.fan.children.map((c) =>
                  c.status === "running"
                    ? { ...c, status: "failed", phase: "cancelled", stopReason: "cancelled" }
                    : c,
                ),
              },
            }
          : t,
      );
      break;
    case "verdict":
      // Rides after `done` (Loop 1's annotation). Attach it to the just-settled
      // turn; the bubble renders inline "unverified" flags when it isn't a pass.
      next.verdict = {
        passed: event.passed,
        score: event.score,
        issues: event.issues ?? [],
        ungroundedClaims: event.ungrounded_claims ?? [],
        kind: event.kind ?? verdictKind(event.ungrounded_claims ?? []),
      };
      break;
    case "history_compacted":
      next.compacted = true;
      break;
    case "general_knowledge":
      // Rides after `done`, like the verdict — but neutral. The backend guarantees
      // it never co-occurs with a verdict, so the bubble shows at most one footer.
      next.generalKnowledge = true;
      break;
    case "subagent_spawned":
      // Attach (or upgrade) a child row on its spawn_subagent tool call. Upsert by
      // child_id: a reconnect replay can't double it, and a placeholder a stray
      // progress/delta already created gets its real persona/label filled in here. Only a
      // never-progressed row resets to "queued" (don't drag a working child back).
      next.tools = withFanChild(next.tools, event.tool_call_id, event.child_id, (c) => ({
        ...c,
        persona: event.persona,
        label: event.label,
        depth: event.depth,
        phase: c.step ? c.phase : "queued",
        wave: event.wave ?? 0,
        fedFrom: event.fed_from ?? [],
      }));
      break;
    case "subagent_progress":
      next.tools = withFanChild(
        next.tools,
        event.tool_call_id,
        event.child_id,
        (c) => ({
          ...c,
          phase: event.phase,
          status: "running",
          step: event.step,
          activity: event.activity || undefined,
        }),
        { treeSpent: event.tree_spent, treeBudget: event.tree_budget },
      );
      break;
    case "subagent_usage":
      // The child's live context fill — drives its per-row context meter. Folds onto the
      // matching child without touching its phase/step (a separate tick from progress).
      next.tools = next.tools.map((t) =>
        t.id === event.tool_call_id && t.fan
          ? {
              ...t,
              fan: {
                ...t.fan,
                children: t.fan.children.map((c) =>
                  c.childId === event.child_id
                    ? { ...c, usedTokens: event.used, contextWindow: event.context_window }
                    : c,
                ),
              },
            }
          : t,
      );
      break;
    case "subagent_delta":
      // The child's live tokens — reasoning folds into the interleaved trace (so a tool
      // call lands where it happened), the answer accumulates separately. It runs
      // non-streaming from the parent's await but forwards its tokens through the sink.
      next.tools = withFanChild(next.tools, event.tool_call_id, event.child_id, (c) =>
        event.channel === "reasoning"
          ? { ...c, liveTrace: appendReasoning(c.liveTrace, event.text) }
          : { ...c, liveText: (c.liveText ?? "") + event.text },
      );
      break;
    case "subagent_tool":
      // Inject the tool call into the trace at the point it occurred — interleaved with
      // the reasoning, not a separate flat list (a 20-search child stays readable).
      next.tools = withFanChild(next.tools, event.tool_call_id, event.child_id, (c) => ({
        ...c,
        activity: undefined,
        liveTrace: [
          ...(c.liveTrace ?? []),
          {
            kind: "tool",
            name: event.name,
            arg: event.arg,
            ok: event.ok,
            ...(event.view ? { view: event.view } : {}),
          },
        ],
      }));
      break;
    case "subagent_note":
      // jerv's direction lands in the helper's work where it arrived, as a step of its own
      // (`message_helper`), so its lane and its chat show what it was told.
      if (event.kind !== "message") break;
      next.tools = withFanChild(next.tools, event.tool_call_id, event.child_id, (c) => ({
        ...c,
        liveTrace: [
          ...(c.liveTrace ?? []),
          { kind: "tool", name: "message_helper", arg: event.text, ok: true },
        ],
      }));
      break;
    case "owner_note_read": {
      const notes = [...(next.notes ?? [])];
      for (const n of event.notes) {
        const read = {
          id: n.id,
          text: n.text,
          sentAt: n.sent_at * 1000,
          readAt: n.read_at * 1000,
          readOn: event.tool_call_id,
          ...(n.relay ? { relay: n.relay } : {}),
          ...(n.files?.length ? { files: n.files } : {}),
        };
        const at = notes.findIndex((m) => m.id === n.id);
        if (at >= 0) notes[at] = read;
        else notes.push(read);
      }
      next.notes = notes;
      break;
    }
    case "subagent_done":
      next.tools = withFanChild(
        next.tools,
        event.tool_call_id,
        event.child_id,
        (c) => ({
          ...c,
          status: event.ok ? "done" : "failed",
          phase: event.stop_reason,
          stopReason: event.stop_reason,
          summary: event.summary,
        }),
        { treeSpent: event.tree_spent, treeBudget: event.tree_budget },
      );
      break;
  }
  return [...messages.slice(0, -1), next];
}

export function endStream(
  messages: TranscriptMessage[],
  reason: string,
  now: number = Date.now(),
): TranscriptMessage[] {
  return applyEvent(messages, { type: "done", stop_reason: reason }, now);
}

/** Did this exchange reach the server AT ALL? True when the buffer ends in the optimistic
 * pair a send appends — the owner's turn and an assistant bubble that never received a
 * token, a tool step, a view or a line of reasoning.
 *
 * NECESSARY, not sufficient, and that distinction is R3f's fifth review, finding 1. This
 * reads the BUFFER, and a POST that succeeded and then lost its socket before the first
 * frame leaves a buffer indistinguishable from one that never left the device. The proof
 * of the other half is the run id (`useFullBrain.recover`): `X-Run-Id` exists only once
 * `/chat` responded, and `record_owner_reply` files the answers before `runlog.start`
 * mints one. So un-sending is honest only when this is true AND no run id was minted —
 * a bubble that took a delta, or a turn that has a run id, is a turn the server HAS, and
 * dropping either would misreport in the other direction. */
export function unsent(messages: TranscriptMessage[] | undefined): boolean {
  if (!messages || messages.length < 2) return false;
  const last = messages[messages.length - 1];
  const before = messages[messages.length - 2];
  return (
    before?.role === "user" &&
    last?.role === "assistant" &&
    last.text === "" &&
    last.reasoning === "" &&
    last.tools.length === 0 &&
    last.views.length === 0 &&
    last.draftCall === undefined
  );
}

/** Which body of a turn's foot strip is open: the reasoning trace, the tool steps, or neither. */
export type FootSection = "none" | "think" | "work";

/** What the live turn just did, as far as the foot strip cares: reasoning (or a tool call
 * being written) started, or the turn settled. */
export type FootSignal = "think" | "settle";

/** The auto-expand state machine for a LIVE turn's foot strip (owner 2026-12-21: "stay on
 * thinking until the turn ends and then minimize it"). Thinking opens the trace, and it stays
 * open through answer text and tool calls until the turn settles, which collapses it. Worked
 * never opens on its own: answer text followed by a tool used to switch the panel to it,
 * which read as the strip jumping tabs mid-turn. */
export function nextAutoSection(signal: FootSignal): FootSection {
  return signal === "think" ? "think" : "none";
}

/** Fold an auto transition into what the panel shows. A section the owner toggled by hand
 * this turn is his: one he left open stays open (even past settle), and one he touched is
 * never auto-opened again — the auto view falls back to closed instead. */
export function reconcileFoot(
  open: FootSection,
  target: FootSection,
  owned: ReadonlySet<FootSection>,
): FootSection {
  if (open !== "none" && owned.has(open)) return open;
  if (target !== "none" && owned.has(target)) return "none";
  return target;
}
